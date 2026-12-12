#!/usr/bin/env python3
import os

import aws_cdk as cdk

from stack import PrismaReviewStack

app = cdk.App()
# us-east-1: the region of the OpenAlex snapshot bucket (s3://openalex), so later engine runs read it
# without cross-region transfer. Override with -c region=<name>.
PrismaReviewStack(app, "PrismaReviewApp",
                  env=cdk.Environment(account=os.environ.get("CDK_DEFAULT_ACCOUNT"),
                                      region=app.node.try_get_context("region") or "us-east-1"))
cdk.Tags.of(app).add("project", "prisma-review")
app.synth()
