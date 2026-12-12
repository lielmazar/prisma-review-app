import json
import os

from aws_cdk import (
    Aws, CfnOutput, Duration, RemovalPolicy, Stack,
    aws_apigatewayv2 as apigw,
    aws_apigatewayv2_authorizers as authz,
    aws_apigatewayv2_integrations as integ,
    aws_cloudfront as cf,
    aws_cloudfront_origins as origins,
    aws_codebuild as codebuild,
    aws_cognito as cognito,
    aws_events as events,
    aws_events_targets as targets,
    aws_iam as iam,
    aws_lambda as lambda_,
    aws_s3 as s3,
    aws_s3_assets as s3_assets,
    aws_s3_deployment as s3deploy,
)
from constructs import Construct

ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
LOCAL_DEV = "http://127.0.0.1:8000"


class PrismaReviewStack(Stack):
    def __init__(self, scope: Construct, cid: str, **kw):
        super().__init__(scope, cid, **kw)

        # --- storage -------------------------------------------------------------
        # Research data and every decision. Versioned and retained: it is the audit trail.
        data = s3.Bucket(self, "Data", versioned=True, enforce_ssl=True,
                         block_public_access=s3.BlockPublicAccess.BLOCK_ALL,
                         encryption=s3.BucketEncryption.S3_MANAGED,
                         removal_policy=RemovalPolicy.RETAIN,
                         # the automatic-run bookkeeping is rewritten every few minutes: keep its old versions a week only
                         lifecycle_rules=[s3.LifecycleRule(id="auto-bookkeeping", prefix="study/auto/",
                                                           noncurrent_version_expiration=Duration.days(7))])
        web = s3.Bucket(self, "Web", enforce_ssl=True,
                        block_public_access=s3.BlockPublicAccess.BLOCK_ALL,
                        encryption=s3.BucketEncryption.S3_MANAGED,
                        removal_policy=RemovalPolicy.DESTROY, auto_delete_objects=True)

        dist = cf.Distribution(
            self, "Site", default_root_object="index.html",
            default_behavior=cf.BehaviorOptions(
                origin=origins.S3BucketOrigin.with_origin_access_control(web),
                viewer_protocol_policy=cf.ViewerProtocolPolicy.REDIRECT_TO_HTTPS,
                cache_policy=cf.CachePolicy.CACHING_OPTIMIZED,
                response_headers_policy=cf.ResponseHeadersPolicy.SECURITY_HEADERS))
        site = f"https://{dist.distribution_domain_name}"

        # --- sign-in: invited users only ---------------------------------------------
        pool = cognito.UserPool(
            self, "Users", self_sign_up_enabled=False,
            sign_in_aliases=cognito.SignInAliases(email=True),
            auto_verify=cognito.AutoVerifiedAttrs(email=True),
            account_recovery=cognito.AccountRecovery.EMAIL_ONLY,
            password_policy=cognito.PasswordPolicy(min_length=12),
            user_invitation=cognito.UserInvitationConfig(
                email_subject="Your account for the PRISMA review app",
                email_body=("<p>Hello,</p><p>You have been added as a researcher to the PRISMA review app "
                            "(LLM-guided PRISMA review on OpenAlex, for Renewable and Sustainable Energy Reviews).</p>"
                            f"<p>Sign in at <a href=\"{site}/\">{site}/</a><br>"
                            "User name: {username}<br>Temporary password: {####}</p>"
                            "<p>At first sign-in you choose your own password (at least 12 characters, with upper- and "
                            "lower-case letters, a digit and a symbol). The temporary password works for 7 days.</p>"
                            "<p>Liel Mazar</p>")),
            removal_policy=RemovalPolicy.RETAIN)
        domain = pool.add_domain("Domain", cognito_domain=cognito.CognitoDomainOptions(
            domain_prefix=self.node.try_get_context("cognito_prefix") or f"prisma-review-{Aws.ACCOUNT_ID}"))
        client = pool.add_client(
            "Web", generate_secret=False, prevent_user_existence_errors=True,
            id_token_validity=Duration.hours(1), access_token_validity=Duration.hours(1),
            refresh_token_validity=Duration.days(30),
            supported_identity_providers=[cognito.UserPoolClientIdentityProvider.COGNITO],
            o_auth=cognito.OAuthSettings(
                flows=cognito.OAuthFlows(authorization_code_grant=True),
                scopes=[cognito.OAuthScope.OPENID, cognito.OAuthScope.EMAIL, cognito.OAuthScope.PROFILE],
                callback_urls=[f"{site}/", f"{LOCAL_DEV}/"], logout_urls=[f"{site}/", f"{LOCAL_DEV}/"]))
        for g, d in [("researchers", "The people of the study: screen, reconcile, edit the protocol and study records"),
                     ("ai-raters", "AI rater accounts: rate through the MCP endpoint only")]:
            cognito.CfnUserPoolGroup(self, f"Group-{g}", user_pool_id=pool.user_pool_id, group_name=g, description=d)

        # --- API -----------------------------------------------------------------
        api = apigw.HttpApi(
            self, "Http",
            cors_preflight=apigw.CorsPreflightOptions(
                allow_origins=[site, LOCAL_DEV],
                allow_methods=[apigw.CorsHttpMethod.GET, apigw.CorsHttpMethod.PUT, apigw.CorsHttpMethod.OPTIONS],
                allow_headers=["authorization", "content-type"], max_age=Duration.hours(1)),
            default_authorizer=authz.HttpUserPoolAuthorizer("Cognito", pool, user_pool_clients=[client]))

        # Sign-in client behind the MCP endpoint's OAuth front (backend/oauth.py). Chat-app connectors
        # (claude.ai, ChatGPT) see this API as their authorization server; Cognito only ever redirects to
        # our /oauth/callback, which returns the user to the chat app.
        mcp_client = pool.add_client(
            "Mcp", generate_secret=False, prevent_user_existence_errors=True,
            access_token_validity=Duration.hours(1), id_token_validity=Duration.hours(1),
            refresh_token_validity=Duration.days(30),
            supported_identity_providers=[cognito.UserPoolClientIdentityProvider.COGNITO],
            o_auth=cognito.OAuthSettings(
                flows=cognito.OAuthFlows(authorization_code_grant=True),
                scopes=[cognito.OAuthScope.OPENID, cognito.OAuthScope.EMAIL, cognito.OAuthScope.PROFILE],
                callback_urls=[f"{api.api_endpoint}/oauth/callback"]))

        # --- the pipeline runner: one CodeBuild build per command (python -m pipeline <args>) ------------------
        src = s3_assets.Asset(self, "PipelineSource", path=ROOT,
                              exclude=["infra", ".git", "web", "tests", "paper", "data", "**/__pycache__", "*.pyc", ".pytest_cache"])
        pipeline = codebuild.Project(
            self, "Pipeline", description="Runs one step of the research pipeline: python -m pipeline <args>",
            source=codebuild.Source.s3(bucket=src.bucket, path=src.s3_object_key),
            environment=codebuild.BuildEnvironment(build_image=codebuild.LinuxBuildImage.STANDARD_7_0,
                                                   compute_type=codebuild.ComputeType.SMALL),
            environment_variables={"DATA_BUCKET": codebuild.BuildEnvironmentVariable(value=data.bucket_name),
                                   "PIPELINE_ARGV": codebuild.BuildEnvironmentVariable(value='["check"]'),
                                   "PIPELINE_ITEM": codebuild.BuildEnvironmentVariable(value="access")},
            timeout=Duration.hours(8), concurrent_build_limit=3,
            build_spec=codebuild.BuildSpec.from_object({
                "version": "0.2", "env": {"shell": "bash"},
                "phases": {
                    "install": {"runtime-versions": {"python": "3.12"}, "commands": ["pip install --quiet boto3 pypdf"]},
                    "build": {"commands": [
                        "python -c 'import json, os; from pipeline.__main__ import main; a = json.loads(os.environ[\"PIPELINE_ARGV\"]); "
                        "print(\"python -m pipeline \" + \" \".join(a), flush=True); main(a)'"]},
                    "post_build": {"commands": [
                        'for d in hashes exports deposit; do if [ -d "$d" ]; then aws s3 cp --recursive --quiet "$d" '
                        '"s3://$DATA_BUCKET/study/artifacts/$PIPELINE_ITEM/$(date -u +%Y%m%dT%H%M%SZ)/$d/"; fi; done']}}}))
        data.grant_read_write(pipeline)
        pipeline.add_to_role_policy(iam.PolicyStatement(
            actions=["secretsmanager:GetSecretValue"],
            resources=[f"arn:aws:secretsmanager:{Aws.REGION}:{Aws.ACCOUNT_ID}:secret:prisma-review/*"]))
        pipeline.add_to_role_policy(iam.PolicyStatement(
            actions=["bedrock:InvokeModel", "bedrock:InvokeModelWithResponseStream"], resources=["*"]))

        fn = lambda_.Function(
            self, "Api", runtime=lambda_.Runtime.PYTHON_3_12, architecture=lambda_.Architecture.ARM_64,
            handler="app.handler", memory_size=512, timeout=Duration.seconds(29),
            code=lambda_.Code.from_asset(os.path.join(ROOT, "backend"),
                                         exclude=["dev_server.py", "__pycache__", "*.pyc"]),
            environment={"DATA_BUCKET": data.bucket_name, "USER_POOL_ID": pool.user_pool_id,
                         "MCP_CLIENT_ID": mcp_client.user_pool_client_id, "COGNITO_DOMAIN": domain.base_url(),
                         "PIPELINE_PROJECT": pipeline.project_name})
        data.grant_read_write(fn)
        fn.add_to_role_policy(iam.PolicyStatement(actions=["cognito-idp:AdminGetUser", "cognito-idp:ListUsersInGroup"],
                                                  resources=[pool.user_pool_arn]))
        fn.add_to_role_policy(iam.PolicyStatement(actions=["codebuild:StartBuild", "codebuild:BatchGetBuilds"],
                                                  resources=[pipeline.project_arn]))
        # The automatic runs (backend/auto.py): check every five minutes, and as soon as a pipeline build ends.
        tick = targets.LambdaFunction(fn, event=events.RuleTargetInput.from_object({"auto": "tick"}))
        events.Rule(self, "AutoTick", schedule=events.Schedule.rate(Duration.minutes(5)), targets=[tick])
        events.Rule(self, "AutoOnBuildEnd", targets=[tick], event_pattern=events.EventPattern(
            source=["aws.codebuild"], detail_type=["CodeBuild Build State Change"],
            detail={"project-name": [pipeline.project_name], "build-status": ["SUCCEEDED", "FAILED", "STOPPED"]}))
        lam = integ.HttpLambdaIntegration("Lambda", fn)
        api.add_routes(path="/api/{proxy+}", methods=[apigw.HttpMethod.GET, apigw.HttpMethod.PUT], integration=lam)
        # The MCP endpoint and OAuth front check tokens themselves, so that unauthenticated requests get the
        # 401 with WWW-Authenticate that MCP clients use to find the authorization server.
        none = apigw.HttpNoneAuthorizer()
        for mcp_path in ("/mcp", "/mcp/research"):
            api.add_routes(path=mcp_path, methods=[apigw.HttpMethod.POST, apigw.HttpMethod.GET, apigw.HttpMethod.DELETE],
                           integration=lam, authorizer=none)
        api.add_routes(path="/.well-known/{proxy+}", methods=[apigw.HttpMethod.GET], integration=lam, authorizer=none)
        api.add_routes(path="/oauth/{proxy+}", methods=[apigw.HttpMethod.GET, apigw.HttpMethod.POST],
                       integration=lam, authorizer=none)
        api.default_stage.node.default_child.add_property_override(
            "DefaultRouteSettings", {"ThrottlingBurstLimit": 50, "ThrottlingRateLimit": 20})

        # --- web app + its runtime config ------------------------------------------
        cfg = {"mode": "cognito", "authDomain": domain.base_url(), "clientId": client.user_pool_client_id,
               "apiUrl": api.api_endpoint, "redirectUri": f"{site}/"}
        s3deploy.BucketDeployment(
            self, "DeployWeb", destination_bucket=web, distribution=dist, distribution_paths=["/*"],
            cache_control=[s3deploy.CacheControl.from_string("no-cache")],
            sources=[s3deploy.Source.asset(os.path.join(ROOT, "web")),
                     s3deploy.Source.data("config.js", "window.APP_CONFIG = " + json.dumps(cfg) + ";")])

        CfnOutput(self, "AppUrl", value=f"{site}/")
        CfnOutput(self, "DataBucket", value=data.bucket_name)
        CfnOutput(self, "UserPoolId", value=pool.user_pool_id)
        CfnOutput(self, "ApiUrl", value=api.api_endpoint)
        CfnOutput(self, "McpUrl", value=f"{api.api_endpoint}/mcp")
        CfnOutput(self, "ResearchMcpUrl", value=f"{api.api_endpoint}/mcp/research")
        CfnOutput(self, "PipelineProject", value=pipeline.project_name)
