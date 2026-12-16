# Hoja Web App

The web app shares the recorder project's Python modules and environment configuration.
Set `RECORDER_SRC_DIR` to the recorder's `src` directory when it is not at
`/code/hoja-ai-restaurant-recorder/src`.

For local runs, copy the recorder repository's `.env.example` to its ignored
`.env` file and fill in the required values. Both services load that one file.
For systemd deployment, both services read `/etc/default/hoja_recorder`; the
recorder's `enable_tanchigou.sh` creates the service definitions and generates
`FLASK_SECRET_KEY` and `HOJA_DOC_API_SECRET` there when absent.

Never commit either environment file. `FLASK_SECRET_KEY` signs web sessions,
and `HOJA_DOC_API_SECRET` authenticates bot requests to the internal document
API. Restart both services after changing a shared secret.

Set `ADMIN_LINE_USER_ID` in the same environment file to grant web admin
access. PostgreSQL connections require `POSTGRES_PASSWORD`; there is no
password embedded in the application.
