import json
import os

from aws_cdk import (
    Aws, CfnOutput, Duration, RemovalPolicy, Stack,
    aws_apigatewayv2 as apigw,
    aws_apigatewayv2_authorizers as authz,
    aws_apigatewayv2_integrations as integ,
    aws_cloudfront as cf,
    aws_cloudfront_origins as origins,
    aws_cognito as cognito,
    aws_iam as iam,
    aws_lambda as lambda_,
    aws_s3 as s3,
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
                         removal_policy=RemovalPolicy.RETAIN)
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
        for g, d in [("admins", "Reconcile, agreement statistics and export"),
                     ("reviewers", "Screen records"),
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

        fn = lambda_.Function(
            self, "Api", runtime=lambda_.Runtime.PYTHON_3_12, architecture=lambda_.Architecture.ARM_64,
            handler="app.handler", memory_size=512, timeout=Duration.seconds(29),
            code=lambda_.Code.from_asset(os.path.join(ROOT, "backend"),
                                         exclude=["dev_server.py", "__pycache__", "*.pyc"]),
            environment={"DATA_BUCKET": data.bucket_name, "USER_POOL_ID": pool.user_pool_id,
                         "MCP_CLIENT_ID": mcp_client.user_pool_client_id, "COGNITO_DOMAIN": domain.base_url()})
        data.grant_read_write(fn)
        fn.add_to_role_policy(iam.PolicyStatement(actions=["cognito-idp:AdminGetUser"], resources=[pool.user_pool_arn]))
        lam = integ.HttpLambdaIntegration("Lambda", fn)
        api.add_routes(path="/api/{proxy+}", methods=[apigw.HttpMethod.GET, apigw.HttpMethod.PUT], integration=lam)
        # The MCP endpoint and OAuth front check tokens themselves, so that unauthenticated requests get the
        # 401 with WWW-Authenticate that MCP clients use to find the authorization server.
        none = apigw.HttpNoneAuthorizer()
        api.add_routes(path="/mcp", methods=[apigw.HttpMethod.POST, apigw.HttpMethod.GET, apigw.HttpMethod.DELETE],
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
