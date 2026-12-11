#!/usr/bin/env python3
import os

import aws_cdk as cdk

from stack import PrismaReviewStack

app = cdk.App()
PrismaReviewStack(app, "PrismaReviewApp",
                  env=cdk.Environment(account=os.environ.get("CDK_DEFAULT_ACCOUNT"),
                                      region=os.environ.get("CDK_DEFAULT_REGION")))
cdk.Tags.of(app).add("project", "prisma-review")
app.synth()
