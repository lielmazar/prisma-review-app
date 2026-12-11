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
                     ("reviewers", "Screen records")]:
            cognito.CfnUserPoolGroup(self, f"Group-{g}", user_pool_id=pool.user_pool_id, group_name=g, description=d)

        # --- API -----------------------------------------------------------------
        fn = lambda_.Function(
            self, "Api", runtime=lambda_.Runtime.PYTHON_3_12, architecture=lambda_.Architecture.ARM_64,
            handler="app.handler", memory_size=512, timeout=Duration.seconds(29),
            code=lambda_.Code.from_asset(os.path.join(ROOT, "backend"),
                                         exclude=["dev_server.py", "__pycache__", "*.pyc"]),
            environment={"DATA_BUCKET": data.bucket_name})
        data.grant_read_write(fn)
        api = apigw.HttpApi(
            self, "Http",
            cors_preflight=apigw.CorsPreflightOptions(
                allow_origins=[site, LOCAL_DEV],
                allow_methods=[apigw.CorsHttpMethod.GET, apigw.CorsHttpMethod.PUT, apigw.CorsHttpMethod.OPTIONS],
                allow_headers=["authorization", "content-type"], max_age=Duration.hours(1)),
            default_authorizer=authz.HttpUserPoolAuthorizer("Cognito", pool, user_pool_clients=[client]))
        api.add_routes(path="/api/{proxy+}", methods=[apigw.HttpMethod.GET, apigw.HttpMethod.PUT],
                       integration=integ.HttpLambdaIntegration("Lambda", fn))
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
