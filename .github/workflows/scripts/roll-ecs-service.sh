#!/usr/bin/env bash
# Shared by deploy.yml's "Roll api"/"Roll matcher" steps: read the
# service's current task definition, swap in the new image for the named
# container, register that as a new revision, then point the service at
# it and wait for the rollout to settle. modules/ecs's own
# `deployment_circuit_breaker` + `rollback` setting is what actually rolls
# a bad deploy back if the new tasks never reach steady state -- this
# script's only job is to kick off the new revision and watch it finish,
# one way or the other.
#
# Expects CLUSTER, SERVICE, FAMILY, CONTAINER and IMAGE as env vars.
set -euo pipefail

aws ecs describe-task-definition --task-definition "$FAMILY" --query 'taskDefinition' \
  | jq --arg image "$IMAGE" --arg container "$CONTAINER" \
      '.containerDefinitions |= map(if .name == $container then .image = $image else . end)
       | del(.taskDefinitionArn, .revision, .status, .requiresAttributes, .compatibilities, .registeredAt, .registeredBy, .tags)' \
  > "/tmp/${CONTAINER}-taskdef.json"

new_arn=$(aws ecs register-task-definition --cli-input-json "file:///tmp/${CONTAINER}-taskdef.json" \
  --query 'taskDefinition.taskDefinitionArn' --output text)
echo "Registered $new_arn"

aws ecs update-service --cluster "$CLUSTER" --service "$SERVICE" --task-definition "$new_arn" >/dev/null
echo "Waiting for $SERVICE to become stable..."
aws ecs wait services-stable --cluster "$CLUSTER" --services "$SERVICE"
echo "$SERVICE is stable on $new_arn"
