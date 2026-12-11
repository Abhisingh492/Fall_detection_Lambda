# Fall detection with Gemini and AWS Lambda

A personal project that analyzes videos for possible falls. The Streamlit dashboard runs locally; S3, Lambda and Gemini perform the processing remotely. Results are model predictions and should be reviewed against the video.

```text
Local Streamlit → S3 video → S3 event → AWS Lambda → Gemini
       ↑                                           ↓
       └──────────── S3 analysis JSON ←────────────┘
```

## Prerequisites

- Python 3.11 or later and an AWS account with an S3 bucket.
- AWS CLI credentials accessible to the local process, with permission to list the bucket and read and upload the required objects. The Lambda uses a separate execution role.
- A deployed Lambda configured with a Gemini API key, a supported model and an S3 event notification for video files. Gemini and AWS services may charge for usage outside applicable allowances.

## Run locally on Windows

From the repository root in PowerShell:

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt
Copy-Item .env.example .env
Copy-Item streamlit_app\.streamlit\secrets.toml.example streamlit_app\.streamlit\secrets.toml
```

Edit `.env`: set `AWS_REGION` and `VIDEO_BUCKET_NAME` to your S3 bucket's region and name. `GEMINI_API_KEY` and `GEMINI_MODEL` are needed when running the Gemini analysis locally. AWS Lambda has its own environment settings and does not read this local `.env`.

Edit `streamlit_app/.streamlit/secrets.toml`: set the username, name, email, password hash and a unique random cookie key. To generate a password hash without putting the password in the command history, run:

```powershell
python -c "from getpass import getpass; from streamlit_authenticator.utilities import Hasher; print(Hasher.hash(getpass('Password: ')))"
```

Place the resulting hash in the `password` field. Keep `.env` and `secrets.toml` private; both are ignored by Git. Alternatively, the app accepts YAML through `STREAMLIT_AUTH_CONFIG` or `STREAMLIT_AUTH_CONFIG_PATH`.

Sign in with your configured AWS CLI profile and confirm the identity. If using the console-based login flow:

```powershell
aws login
aws sts get-caller-identity
streamlit run streamlit_app/app.py
```

Open the local URL printed by Streamlit and sign in with the dashboard credentials. Your AWS CLI login and dashboard login are separate. A named AWS profile can be selected with `$env:AWS_PROFILE = 'profile-name'` before starting Streamlit.

## Use the dashboard

Navigate to a folder and upload an MP4, MOV or AVI file below 25 MiB. A successful upload puts the video in S3; Lambda analysis runs separately. Refresh and open the analysis folder after processing. The default output is `analysis/<input path>/<video name>.json`. Existing videos remain in their original folders.

S3 notification filters must match the file extension and avoid triggering on generated JSON. For the current AWS setup, lowercase and uppercase supported extensions are configured; mixed-case extensions need matching filters. Uploading an object with the same key replaces the existing object.

## Local Gemini check

```powershell
python test_lambda_local.py path\to\video.mp4
```

The harness calls Gemini directly with the local file. Without a path it performs a dry run and does not analyze a video. It does not simulate an S3 event or upload the analysis to S3.

## Lambda configuration

The existing AWS pipeline uses `lambda_function.lambda_handler`, Python 3.13 on x86_64, and the `google-genai` SDK. Set `GEMINI_API_KEY` and `GEMINI_MODEL` in the Lambda environment. `OUTPUT_BUCKET` defaults to the input bucket and `OUTPUT_PREFIX` defaults to `analysis/`. The execution role needs S3 object read access, write access to the output prefix and CloudWatch Logs permissions; metrics publishing also requires its corresponding CloudWatch permission.

When updating Lambda, include `lambda_function.py`, `logging_config.py`, and compatible dependencies in a ZIP built for the Lambda Linux runtime and architecture. The legacy `buildspec.yml` is not the manual deployment process and does not include all required source files. Validate the package and trigger configuration before deployment.

## Troubleshooting and cost

- **AWS credentials not found:** sign in with the intended AWS profile and restart Streamlit. CLI login credentials require the `botocore[crt]` dependency in `requirements.txt`.
- **Upload appears but analysis does not:** check the S3 notification filters, Lambda invocation and CloudWatch logs; confirm the Lambda model and key are configured. Do not share credentials or raw sensitive logs.
- **Dashboard shows old results:** refresh the app and navigate to the relevant analysis folder. Analysis is asynchronous.
- **Costs:** no public dashboard is hosted. S3 storage and requests, Lambda, CloudWatch and Gemini usage can still incur charges; check AWS Billing and Google usage. Budget alerts do not cap spending.

## License

This project is available under the [MIT License](LICENSE).
