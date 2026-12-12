#!/bin/sh
# Local AWS stand-ins (localstack): recordings bucket. SQS queues are added with the workers that use them.
set -e
awslocal s3 mb s3://doordesk-local || true
echo "localstack ready"
