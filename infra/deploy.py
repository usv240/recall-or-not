"""Deploy Recall or Not to your own AWS account with boto3 only (no extra dependencies).

Creates or updates: a DynamoDB table, one IAM role, one Lambda function (Python 3.12)
with a public Function URL.

Usage:  python infra/deploy.py
        python infra/deploy.py --placeholder   (first deploy, before the app exists)
"""
import io
import json
import os
import sys
import time
import zipfile

import boto3
from botocore.exceptions import ClientError

REGION = os.environ.get("RON_REGION", "us-west-2")
NAME = "recall-or-not"
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

session = boto3.Session(region_name=REGION)
iam = session.client("iam")
ddb = session.client("dynamodb")
lam = session.client("lambda")
account = session.client("sts").get_caller_identity()["Account"]

PLACEHOLDER = (
    "def handler(event, context):\n"
    "    return {'statusCode': 200, 'headers': {'content-type': 'text/html'},"
    " 'body': '<h1>Recall or Not?</h1><p>The court is setting up. Back in a minute.</p>'}\n"
)


def log(msg):
    print(f"[deploy] {msg}", flush=True)


def ensure_table():
    try:
        ddb.create_table(
            TableName=NAME,
            AttributeDefinitions=[{"AttributeName": "pk", "AttributeType": "S"}],
            KeySchema=[{"AttributeName": "pk", "KeyType": "HASH"}],
            BillingMode="PAY_PER_REQUEST",
        )
        log("table created")
    except ClientError as e:
        if e.response["Error"]["Code"] != "ResourceInUseException":
            raise
    ddb.get_waiter("table_exists").wait(TableName=NAME)
    return f"arn:aws:dynamodb:{REGION}:{account}:table/{NAME}"


def ensure_role(table_arn):
    role_name = f"{NAME}-lambda"
    trust = {"Version": "2012-10-17", "Statement": [
        {"Effect": "Allow", "Principal": {"Service": "lambda.amazonaws.com"}, "Action": "sts:AssumeRole"}]}
    created = False
    try:
        arn = iam.create_role(RoleName=role_name, AssumeRolePolicyDocument=json.dumps(trust))["Role"]["Arn"]
        created = True
    except ClientError as e:
        if e.response["Error"]["Code"] != "EntityAlreadyExists":
            raise
        arn = iam.get_role(RoleName=role_name)["Role"]["Arn"]
    policy = {"Version": "2012-10-17", "Statement": [
        {"Effect": "Allow", "Action": ["logs:CreateLogGroup", "logs:CreateLogStream", "logs:PutLogEvents"], "Resource": "*"},
        {"Effect": "Allow", "Action": ["dynamodb:GetItem", "dynamodb:PutItem", "dynamodb:UpdateItem", "dynamodb:Query", "dynamodb:Scan"], "Resource": table_arn},
        {"Effect": "Allow", "Action": ["bedrock:InvokeModel", "bedrock:Converse"], "Resource": "*"},
        {"Effect": "Allow", "Action": ["polly:SynthesizeSpeech"], "Resource": "*"},
        {"Effect": "Allow", "Action": ["xray:PutTraceSegments", "xray:PutTelemetryRecords"], "Resource": "*"},
    ]}
    iam.put_role_policy(RoleName=role_name, PolicyName="inline", PolicyDocument=json.dumps(policy))
    if created:
        log("waiting for the new IAM role to propagate")
        time.sleep(10)
    return arn


def build_zip():
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        if "--placeholder" in sys.argv:
            z.writestr("handler.py", PLACEHOLDER)
        else:
            app_dir = os.path.join(ROOT, "app")
            for f in os.listdir(app_dir):
                if f.endswith(".py") and not f.startswith("test_"):
                    z.write(os.path.join(app_dir, f), f)
            for sub in ("web", "data"):
                d = os.path.join(ROOT, sub)
                if os.path.isdir(d):
                    for base, _, files in os.walk(d):
                        for f in files:
                            full = os.path.join(base, f)
                            z.write(full, os.path.relpath(full, ROOT))
    return buf.getvalue()


def main():
    table_arn = ensure_table()
    role = ensure_role(table_arn)
    code = build_zip()
    log(f"zip is {len(code) / 1e6:.2f} MB")
    env = {"Variables": {
        "TABLE_NAME": NAME,
        "READER_MODEL_ID": "us.anthropic.claude-sonnet-4-6",
        "CHECKER_MODEL_ID": "us.anthropic.claude-haiku-4-5-20251001-v1:0",
        "BACKUP_MODEL_IDS": "global.anthropic.claude-sonnet-4-6,us.anthropic.claude-haiku-4-5-20251001-v1:0",
    }}
    try:
        lam.get_function(FunctionName=NAME)
        lam.update_function_code(FunctionName=NAME, ZipFile=code)
        lam.get_waiter("function_updated_v2").wait(FunctionName=NAME)
        lam.update_function_configuration(FunctionName=NAME, Environment=env, Timeout=120, MemorySize=1024,
                                          Role=role, TracingConfig={"Mode": "Active"})
        log("function updated")
    except ClientError as e:
        if e.response["Error"]["Code"] != "ResourceNotFoundException":
            raise
        for attempt in range(6):
            try:
                lam.create_function(FunctionName=NAME, Runtime="python3.12", Architectures=["x86_64"], Role=role,
                                    Handler="handler.handler", Code={"ZipFile": code}, Timeout=120, MemorySize=1024,
                                    Environment=env, TracingConfig={"Mode": "Active"})
                break
            except ClientError as ce:
                if "role" in str(ce).lower() and attempt < 5:
                    time.sleep(5)
                    continue
                raise
        log("function created")
    lam.get_waiter("function_updated_v2").wait(FunctionName=NAME)
    try:
        url = lam.create_function_url_config(FunctionName=NAME, AuthType="NONE")["FunctionUrl"]
    except ClientError as e:
        if e.response["Error"]["Code"] != "ResourceConflictException":
            raise
        url = lam.get_function_url_config(FunctionName=NAME)["FunctionUrl"]
    for sid, kwargs in (
        ("public-url", {"Action": "lambda:InvokeFunctionUrl", "FunctionUrlAuthType": "NONE"}),
        ("public-url-invoke", {"Action": "lambda:InvokeFunction", "InvokedViaFunctionUrl": True}),
    ):
        try:
            lam.add_permission(FunctionName=NAME, StatementId=sid, Principal="*", **kwargs)
        except Exception as e:
            if "ResourceConflict" not in str(e):
                log(f"permission {sid}: {str(e)[:120]}")
    try:  # observability: one CloudWatch dashboard over the Embedded Metric Format metrics and Lambda health
        m = lambda name, stat="Average": ["RecallOrNot", name, {"stat": stat}]
        widgets = [
            {"type": "metric", "x": 0, "y": 0, "width": 12, "height": 6, "properties": {
                "title": "Round latency by step (ms)", "region": REGION, "view": "timeSeries", "period": 60,
                "metrics": [m("TotalMs"), m("ReadMs"), m("RecordMs"), m("AiAloneMs"), m("VoiceMs")]}},
            {"type": "metric", "x": 12, "y": 0, "width": 12, "height": 6, "properties": {
                "title": "Games, failovers and cached record answers", "region": REGION, "view": "timeSeries", "period": 60,
                "metrics": [m("Games", "Sum"), m("Failovers", "Sum"), m("CachedRecord", "Sum"), m("AiAloneRight", "Sum")]}},
            {"type": "metric", "x": 0, "y": 6, "width": 24, "height": 6, "properties": {
                "title": "Lambda health", "region": REGION, "view": "timeSeries", "period": 60,
                "metrics": [["AWS/Lambda", "Invocations", "FunctionName", NAME, {"stat": "Sum"}],
                            ["AWS/Lambda", "Errors", "FunctionName", NAME, {"stat": "Sum"}],
                            ["AWS/Lambda", "Throttles", "FunctionName", NAME, {"stat": "Sum"}],
                            ["AWS/Lambda", "ConcurrentExecutions", "FunctionName", NAME, {"stat": "Maximum"}],
                            ["AWS/Lambda", "Duration", "FunctionName", NAME, {"stat": "p95"}]]}},
        ]
        session.client("cloudwatch").put_dashboard(DashboardName=NAME, DashboardBody=json.dumps({"widgets": widgets}))
        log("dashboard ready")
    except Exception as e:
        log(f"dashboard: {str(e)[:120]}")
    with open(os.path.join(ROOT, "infra", "outputs.json"), "w") as f:
        json.dump({"url": url, "region": REGION, "function": NAME}, f, indent=2)
    log(f"LIVE: {url}")


if __name__ == "__main__":
    main()
