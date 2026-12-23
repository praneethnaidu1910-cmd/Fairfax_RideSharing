#!/bin/sh
# Assembles DATABASE_URL from separate DB_HOST/DB_PORT/DB_NAME/DB_USER
# (plain task-definition environment) and DB_PASSWORD (injected from the
# RDS-managed Secrets Manager secret via this task definition's own
# `secrets` block) instead of taking one ready-made DATABASE_URL secret,
# because `manage_master_user_password` (modules/rds) hands Postgres'
# own username/password to Secrets Manager -- not a full connection
# string -- so something has to build one. URL-encodes both pieces
# (python3 is already on the image for this, no new dependency) since
# nothing here can promise the generated password avoids every character
# that's special inside a URL (`@`, `:`, `/`, ...).
set -e
DATABASE_URL=$(python3 - <<'PY'
import os
import urllib.parse

print(
    "postgresql://{}:{}@{}:{}/{}?sslmode=require".format(
        urllib.parse.quote(os.environ["DB_USER"], safe=""),
        urllib.parse.quote(os.environ["DB_PASSWORD"], safe=""),
        os.environ["DB_HOST"],
        os.environ["DB_PORT"],
        os.environ["DB_NAME"],
    )
)
PY
)
export DATABASE_URL
exec ${exec_command}
