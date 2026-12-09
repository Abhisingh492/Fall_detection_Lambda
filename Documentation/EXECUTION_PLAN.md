# Fall Detection Lambda — Execution Plan

**Project:** Fall_detection_Lambda  
**Branch:** `dev` (working), `main` (untouched)  
**Mode:** Local-first → AWS Free Tier deployment → GitHub push  
**Model:** Gemini only (comparison scope dropped per agreement)  
**Budget:** 100% AWS Free Tier — no CodeBuild, no CI/CD  

## Repo Status (Baseline)

| Item | Value |
|------|-------|
| Git remote | `git@github.com:Abhisingh492/Fall_detection_Lambda.git` |
| Active branch | `dev` |
| Protected branch | `main` (do not touch until final) |
| Current commit | `0f4eb68` — "updated output response" |
| Working tree | Clean (before this plan execution) |

## Overall Architecture (Simplified — Gemini Only)

```
User uploads video → Streamlit UI → S3 Bucket → S3 Event Trigger → AWS Lambda → Gemini API → Analysis JSON → S3 → Streamlit Dashboard displays result
```

## Phase 0: Environment & Credentials Setup

**Objective:** Prepare local dev environment and secure personal credentials before any code changes.

### Tasks
1. Fork/Clone the repo to your local machine on the `dev` branch.
2. Create `.env.example` with placeholder variables (no real secrets):
   - `GEMINI_API_KEY=your_google_ai_studio_key`
   - `AWS_REGION=us-east-1`
   - `S3_BUCKET_NAME=your-fall-detection-bucket`
   - `OUTPUT_BUCKET=` (optional, same as input)
   - `STREAMLIT_AUTH_CONFIG` (YAML string or path)
3. Create `.env` (local only, never commit) with your actual values.
4. Update `.gitignore` to exclude: `.env`, `.streamlit/secrets.toml`, `__pycache__/`, `build/`, `*.zip`, `unzipped_package/`, `.venv/`
5. Install Python 3.11+ and create a virtual environment.
6. Install dependencies: `boto3`, `google-generativeai`, `streamlit`, `streamlit-authenticator`, `PyYAML`.

### Manual Testing (Phase 0)
- [ ] `python --version` returns 3.11+
- [ ] `pip install -r requirements.txt` succeeds without errors
- [ ] `.env` loads correctly (test with a simple Python print)

### Exit Criteria (Phase 0)
- Local environment runs Python 3.11+ + all packages
- `.env.example` exists with no real secrets

## Phase 1: Lambda Logic — Local Unit Testing (Gemini Only)

**Objective:** Validate the core fall-detection Lambda logic locally with your Gemini API key, before touching AWS.

### Tasks
1. Copy `lambda_function.py` to a local test script (e.g., `test_lambda_local.py`).
2. Replace hardcoded env reads with `os.environ.get(...)` or `python-dotenv` loading from `.env`.
3. Create a small test video file (MP4, under 25MB) — record a short clip or use a sample.
4. Write a local test harness that:
   - Calls `analyze_video_with_gemini(video_path)` directly
   - Prints the parsed JSON result
   - Validates the output schema (`Timestamp`, `fall`, `fakefall`, `objects_present`, `description`)
5. Remove model comparison code (confirm only Gemini remains).
6. Remove org-specific hardcoded values (bucket names, etc. — make them env vars).

### Manual Testing (Phase 1)
- [ ] Run `python test_lambda_local.py` with your test video
- [ ] Gemini API returns valid JSON with all required keys
- [ ] `fall` boolean is correct for your test video (fall vs no-fall)
- [ ] `fakefall` is correctly `false` for real falls
- [ ] `description` is 2-3 sentences
- [ ] Temp file is cleaned up after execution
- [ ] Error handling: invalid API key → clear error message; missing file → clear error

### Exit Criteria (Phase 1)
- Lambda logic processes a local video via Gemini successfully
- Output JSON matches the expected schema
- No org credentials remain in code

## Phase 2: Streamlit Frontend — Local Testing

**Objective:** Get the Streamlit dashboard running locally with your credentials and S3 bucket.

### Tasks
1. Move `unzipped_package/` contents into a `streamlit_app/` folder in the repo root.
2. Update `app.py`:
   - Replace hardcoded `DEFAULT_BUCKET = "s3-fall-detection-poc-gemini"` with env var `VIDEO_BUCKET_NAME`
   - Replace hardcoded admin credentials with env var / Streamlit secrets loading
   - Remove org email/name from fallback auth config
   - Keep version badge but bump to `v2.0.0` or `v1.0.0`
3. Create `.streamlit/secrets.toml.example` with placeholder auth config (no real password hash).
4. Generate your own password hash using `streamlit_authenticator.utilities.Hasher` for local `.streamlit/secrets.toml`.
5. Configure `.streamlit/config.toml` (max upload 50MB, CORS off).

### Manual Testing (Phase 2)
- [ ] `streamlit run streamlit_app/app.py` starts without errors
- [ ] Login page appears with your credentials
- [ ] Can navigate S3 folders (root / parent / subfolders)
- [ ] Can upload a video file (<25MB)
- [ ] Video preview plays via presigned URL
- [ ] JSON analysis files render in expanders (if any exist in bucket)
- [ ] File size warning appears for files >25MB

### Exit Criteria (Phase 2)
- Streamlit runs locally on `http://localhost:8501`
- Authentication works with your personal credentials
- Video upload and preview function against your S3 bucket
- `.gitignore` blocks secrets and build artifacts

## Phase 3: Local End-to-End Integration

## Phase 4: AWS Free Tier Infrastructure Setup

**Objective:** Provision the AWS resources needed for production deployment, staying within free tier limits.

### Tasks
1. **S3 Bucket:** Create bucket for videos + analysis outputs. Skip versioning (costs more).
2. **IAM Role for Lambda:** Create role with `AmazonS3ReadOnlyAccess` (or custom) + `CloudWatchLogs` write permissions.
3. **IAM Role for Elastic Beanstalk:** Create role with S3 read/write access so Streamlit can list/upload to your bucket.
4. **Lambda Function:** Create `VideoProcessorFunction` (Python 3.11), upload `lambda_function.py` + dependencies as ZIP manually (Console or CLI — no CodeBuild).
5. **S3 Event Notification:** Configure PutObject trigger on your bucket to invoke the Lambda.
6. **Elastic Beanstalk Application:** Create environment (Python platform) for Streamlit deployment.
7. **Security Groups / VPC:** Default settings are fine for free tier.

### Manual Testing (Phase 4)
- [ ] AWS Console: S3 bucket exists and is accessible
- [ ] IAM roles created with least privilege
- [ ] Lambda visible in console with correct runtime

## Phase 5: Lambda Deployment & S3 Trigger Configuration

**Objective:** Deploy the Lambda function to AWS and wire it to S3 events.

### Tasks
1. **Package Lambda:** Zip `lambda_function.py` + installed dependencies (boto3, google-generativeai).
2. **Upload to AWS:** Use AWS Console or `aws lambda update-function-code`.
3. **Set environment variables** in Lambda config:
   - `GEMINI_API_KEY`
   - `OUTPUT_BUCKET`
   - `OUTPUT_PREFIX=analysis/`
   - `GEMINI_MODEL=models/gemini-2.5-pro`
   - `METRICS_NAMESPACE=FallDetection`
4. **Configure S3 Event Notification:** Bucket → Properties → Event notifications → Send to Lambda on `s3:ObjectCreated:*`.
5. **Test via Console:** Upload a video directly to S3 (not via Streamlit) and confirm Lambda triggers and writes JSON.

### Manual Testing (Phase 5)
- [ ] AWS Console upload → Lambda triggers automatically
- [ ] CloudWatch logs show successful execution
- [ ] Analysis JSON appears in output prefix/folder

## Phase 6: Streamlit Deployment on Elastic Beanstalk (Free Tier)

**Objective:** Deploy the Streamlit frontend to Elastic Beanstalk for public access.

### Tasks
1. **Prepare deployment package:**
   - `streamlit_app/app.py`
   - `streamlit_app/requirements.txt`
   - `streamlit_app/Procfile`
   - `streamlit_app/.streamlit/config.toml`
   - `.platform/nginx/conf.d/client-max-body.conf` (50MB limit)
   - `.ebextensions/01_upload_limits.config` (50MB upload limit)
2. **Do NOT commit** `.streamlit/secrets.toml` with real passwords. Use environment variables in EB configuration instead.
3. **Create EB Application:** Python platform, single instance (free tier).
4. **Configure EB Environment Variables:**
   - `VIDEO_BUCKET_NAME`
   - `AWS_REGION`
   - `STREAMLIT_AUTH_CONFIG` (YAML string with your credentials) OR use `.ebextensions` to inject `secrets.toml`
5. **Deploy:** Upload ZIP via EB Console or `eb deploy`.
6. **Verify CNAME/URL:** Note the public Elastic Beanstalk URL.

### Manual Testing (Phase 6)
- [ ] EB environment health is Green
- [ ] Public URL loads Streamlit login page
- [ ] Login works with your credentials
- [ ] Can upload video via public URL

## Phase 7: End-to-End Cloud Testing & Free Tier Validation

**Objective:** Confirm everything works end-to-end in AWS and stays within free tier limits.

### Tasks
1. Record test videos:
   - Video A: No fall (person walking normally)
   - Video B: Actual fall (staged safely)
   - Video C: Fake/acted fall
2. Run full flow via public Streamlit URL for each video.
3. Verify results:
   - Video A → `fall: false`
   - Video B → `fall: true`
   - Video C → `fakefall: true` (if detectable) or review description
4. Check AWS Billing Dashboard: Confirm $0.00 or negligible charges (free tier).
5. Check CloudWatch metrics: Lambda latency, invocation count, errors.

### Manual Testing (Phase 7)
- [ ] All 3 test videos processed correctly
- [ ] JSON results displayed in Streamlit
- [ ] AWS billing shows free-tier usage only

## Phase 8: GitHub Repository Preparation & Push

**Objective:** Clean up the repo and push to your GitHub as a portfolio project.

### Tasks
1. **Remove artifacts:**
   - Delete `aws-deployment-package-v2.3-25mb.zip` (org artifact)
   - Delete `unzipped_package/` (extracted working copy, or move contents properly into `streamlit_app/`)
   - Delete `__pycache__/`, `.venv/`, `build/`, `*.zip`
2. **Write comprehensive `README.md`:**
   - Project title & description
   - Architecture diagram (text-based or Mermaid)
   - Features (fall detection, S3 upload, Streamlit UI)
   - Prerequisites (Python 3.11, AWS account, Gemini API key)
   - Installation steps (`git clone`, `pip install`, `.env` setup)
   - Local run instructions (`streamlit run`, `python lambda_function.py`)
   - AWS deployment instructions (S3, Lambda, Elastic Beanstalk)
   - Environment variables table
   - Screenshots of the dashboard (add after Phase 7)
   - License (MIT)
3. **Add `LICENSE` file** (MIT).
4. **Final `.gitignore` review** — confirm no secrets can leak.
5. **Commit on `dev` branch** with descriptive message.
6. **Push `dev` to GitHub.**
7. **(Optional)** Create PR and merge to `main` when ready for public showcase.

### Manual Testing (Phase 8)
- [ ] `git status` shows only intended files (no `.env`, no secrets, no zip)
- [ ] `pip install -r requirements.txt` works from clean clone
- [ ] README instructions are accurate and followable by a stranger

## Summary: Branch Strategy

| Branch | Purpose | Status |
|--------|---------|--------|
| `main` | Production / public showcase | **Untouched** — only merge when complete |
| `dev` | All development work | **Active** — implement phases here |

## Recommended Order of Execution

```
Phase 0 → Phase 1 → Phase 2 → Phase 3 → Phase 4 → Phase 5 → Phase 6 → Phase 7 → Phase 8
```

Do not skip manual testing at the end of each phase. If a phase fails, fix it before moving to the next.

---

**Document Location:** `Documentation/EXECUTION_PLAN.md`  
**Last Updated:** 12/9/2026  
**Next Action:** Start Phase 0
- [ ] Public GitHub repo URL works

### Exit Criteria (Phase 8)
- Repository is clean, public-ready, and showcases your work
- `main` branch remains stable; `dev` has all the work
- [ ] No error logs in Lambda CloudWatch

### Exit Criteria (Phase 7)
- Production-like flow verified end-to-end
- Zero unexpected AWS charges
- [ ] Can view videos and JSON analysis

### Exit Criteria (Phase 6)
- Streamlit accessible via public Elastic Beanstalk URL
- Full upload → analyze → view flow works in the cloud
- [ ] JSON content is valid and matches expected schema

### Exit Criteria (Phase 5)
- S3 upload automatically triggers Lambda
- Analysis JSON is written to S3 without manual intervention
- [ ] Elastic Beanstalk environment launched successfully

### Exit Criteria (Phase 4)
- All AWS resources provisioned within free tier
- Lambda can be invoked manually from console

**Objective:** Connect Lambda + Streamlit locally using real S3 + Gemini, simulating the full production flow without deploying to AWS yet.

### Tasks
1. Create an S3 bucket in your AWS account (free tier) for testing.
2. Configure Lambda environment variables locally (`GEMINI_API_KEY`, `OUTPUT_BUCKET`, `OUTPUT_PREFIX`, etc.).
3. Manually trigger the flow:
   - Upload a video to S3 via Streamlit UI
   - Run Lambda locally (simulate S3 event) to process that video
   - Verify analysis JSON appears in S3
   - Refresh Streamlit and confirm JSON appears alongside the video
4. Test edge cases:
   - Video with no fall → `fall: false`
   - Video with a fall → `fall: true`
   - Corrupted/empty file → error handling

### Manual Testing (Phase 3)
- [ ] Video uploaded via Streamlit lands in S3
- [ ] Local Lambda processes it and writes JSON back to S3
- [ ] Streamlit dashboard displays both video and analysis JSON
- [ ] Fall detection result matches ground truth (you know what's in your video)
- [ ] JSON key names match what Streamlit expects to render

### Exit Criteria (Phase 3)
- Full loop works: Streamlit upload → S3 → Lambda → Gemini → S3 JSON → Streamlit display
- No hardcoded org secrets anywhere