# Fall Detection — Execution Plan

**Last updated:** 12 December 2026
**Goal:** Run the Streamlit dashboard locally, process uploaded videos with the existing AWS Lambda and Gemini, and document the project in a personal repository.
**Scope:** Personal local dashboard; no public website or dashboard hosting. The S3 bucket and Lambda remain on AWS. Gemini only; manual Lambda deployment, with no CodeBuild or CI/CD. The working project is on `main`, the sole local and remote branch.

## Architecture and current position

`Local Streamlit → S3 video → S3 event → AWS Lambda → Gemini → S3 analysis JSON → Streamlit`

- The local dashboard login works. Existing S3 videos and analysis JSON are visible.
- A dashboard upload appeared in S3 and the analysis appeared in the dashboard. The upload success message remains visible after refresh.
- The current Lambda was deployed with `google-genai`. Two new dashboard uploads produced accurate analysis JSON and one invocation each, as reported by the user.
- Lambda runs Python 3.13 on x86_64 with 256 MB memory and a 300-second timeout. A sample run used 169 MB. S3 triggers are filtered by supported video suffixes so analysis JSON does not trigger another invocation.
- Local Gemini analysis was previously exercised with a sample video, according to the user. The current code and full set of Phase 1 checks remain to be verified.
- The structured record creation was corrected after logs showed `details: null`; Lambda info and debug logs were observed without errors. Verify structured details and duplicate handling across both applications.
- Local AWS CLI login was configured, and the project requirements were updated for the CLI login credential provider. Set up a dedicated, least-privilege development identity with temporary credentials and MFA; reserve root for account setup and recovery.

Statuses below reflect reported observations, not a fresh audit of AWS resources.

## Phase 0 — Local environment and account safety

- [x] Local virtual environment and AWS CLI used to access S3.
- [ ] Confirm Python 3.11+ and install root `requirements.txt` in the virtual environment.
- [ ] Confirm local `.env` and Streamlit secrets are excluded from Git. Never print credentials or include them in a deployment archive.
- [ ] Set up a dedicated development identity with temporary credentials, MFA, and access limited to this project. Give the Lambda its own execution role.
- [ ] Review AWS billing, Free Tier eligibility, credits and current usage. Configure a budget alert; alerts do not impose a spending limit. Review Gemini usage and pricing separately.

Exit: local dependencies and credentials work; account access and cost monitoring are understood.

## Phase 1 — Verify local Gemini analysis

The harness calls `analyze_video_with_gemini` directly; it does not simulate the S3 event or write the resulting JSON to S3. Without a video path it runs only a dry run.

- [ ] Run `python test_lambda_local.py path/to/video.mp4` with a short sample and the intended local Gemini key and model.
- [ ] Check the returned JSON contains `Timestamp`, `fall`, `fakefall`, `objects_present` and `description` with appropriate types and plausible values.
- [ ] Check a no-fall sample and a safely staged fall; record expected limitations of model judgments.
- [ ] Check understandable errors for a missing file and invalid Gemini key, and confirm uploaded Gemini files are cleaned up.
- [ ] Review the local harness's assumption that `fall` and `fakefall` cannot both be true against the intended meaning of a staged fall.

Exit: the current local code produces valid, useful output for a sample and failures can be diagnosed.

## Phase 2 — Local dashboard and logging

- [x] Login succeeds; existing videos and JSON are visible.
- [x] A video uploaded from the dashboard appeared in S3 and in the dashboard after restart.
- [x] Show a durable upload success message after refresh; the user confirmed the analysis appeared in the folder.
- [ ] Fix structured logging so events, details and exception tracebacks are emitted once and promptly; verify both Lambda and Streamlit. Redact credentials, cookies, tokens and secrets. Avoid logging video bytes or sensitive authentication bodies.
- [ ] Check folder navigation, video preview, JSON display and the over-25 MB warning. Confirm `VIDEO_BUCKET_NAME` selects the intended bucket.

Exit: the dashboard shows upload results reliably and logs carry actionable errors.

## Phase 3 — Local integration (optional diagnostic path)

The local dashboard uploads to real S3. S3 invokes the AWS Lambda configured in its notification; it does not automatically run the local Python file. If needed, invoke `lambda_handler` locally with a simulated S3 event and verify that it downloads the video and writes JSON to the intended bucket. The existing local test harness only exercises Gemini analysis, so a separate invocation mechanism is needed. Do not run a second analysis unintentionally when the cloud trigger is active.

- [ ] If using this path, verify local S3 read/write permissions and the output key, and inspect the JSON in the dashboard.

## Phase 4 — AWS resources and deployment preparation

- [x] An S3 bucket and Lambda trigger exist; a prior upload reached Lambda.
- [x] Identify the function, region, runtime, architecture, handler, existing layers and trigger filters.
- [ ] Record a reproducible deployment process and rollback approach.
- [ ] Review the Lambda execution role: it needs S3 read access to input objects, S3 write access to output objects and CloudWatch Logs permissions; grant CloudWatch metric permissions if metrics publishing is required. Scope resources appropriately.
- [x] Filter notifications by `.mp4`, `.mov`, `.avi` and uppercase equivalents; a sample output triggered no additional invocation.
- [ ] Verify URL-encoded S3 object keys and review multiple-record handling.
- [ ] Correct the deployment process: include `lambda_function.py`, `logging_config.py` and the current `google-genai` dependencies. The existing `buildspec.yml` omits `logging_config.py` and is not the planned manual deployment route.
- [x] Build dependencies for Linux Python 3.13 x86_64 and check imports in the matching Lambda container.
- [ ] Review Lambda timeout, memory, temporary storage, supported Gemini model, network access, and API key configuration. Keep the key out of code and archives.
- [x] Remove the duplicate Gemini generation call and decode S3 event object keys.
- [ ] Review response handling and verify structured logging details.

Exit: a reviewable deployment artifact matches the function runtime, permissions, trigger and current code, with rollback available.

## Phase 5 — Update Lambda and verify the cloud pipeline

- [x] Deploy the updated package and confirm the Lambda update succeeded.
- [x] Configure `GEMINI_API_KEY` and the required `GEMINI_MODEL` on Lambda; the output bucket and prefix use their defaults.
- [x] Upload new videos, inspect the resulting JSON in the local dashboard, and confirm accurate results and one invocation per sample.
- [x] Review a CloudWatch report after increasing memory to 256 MB; the sample used 169 MB.
- [ ] Continue to monitor AWS and Gemini usage and investigate unexpected errors.

Exit: one new dashboard upload automatically produces valid JSON visible in the dashboard, without recursive events.

## Phase 6 — Local dashboard setup and personal use

The dashboard runs on the developer's computer. S3, Lambda, CloudWatch and Gemini remain external services; local-only hosting does not make their usage free. The account's original EC2 Free Tier period has expired, so no Elastic Beanstalk environment or public dashboard is planned.

- [x] Confirm local dashboard login, S3 browsing, upload and analysis display work with the deployed pipeline.
- [x] Document Python and dependency setup, local AWS authentication, `VIDEO_BUCKET_NAME`, region, Streamlit authentication configuration, and the command to start the app.
- [x] Verify the upload success message and confirm the analysis appears after processing.
- [ ] Confirm the dashboard can be restarted and used locally with no public hosting infrastructure.

Exit: the dashboard is usable locally and its setup is documented for the personal repository.

## Phase 7 — End-to-end verification and cost review

- [x] User completed the end-to-end checks and reported that everything is working.
- [x] Review AWS Billing and Gemini usage as part of the user's Phase 7 checks. Continue monitoring: allowances and costs can change.
- [ ] Clean up temporary resources that are no longer needed and confirm the cost monitoring remains active.

Exit: the local dashboard and AWS processing flow work and observed costs are understood.

## Phase 8 — Repository and handoff

The obsolete deployment ZIP was removed from the current tree and rewritten out of the cleaned repository history before updating GitHub. The old checkout and existing clones can still contain it; rotate any credentials from the archive if still in use.

- [ ] Review repository changes and remove unwanted deployment artifacts only after confirming they are no longer needed; preserve local credentials and the working virtual environment unless removal is explicitly intended.
- [ ] Document the local-dashboard architecture, prerequisites, local setup, environment variables, Linux-compatible Lambda packaging, AWS permissions, testing, troubleshooting and costs in README; add screenshots or a demo if useful.
- [x] Review secret exclusions and add the MIT license. A basic key-pattern scan found no matches in tracked source; confirm old archive credentials have been replaced if still active.
- [x] Fresh-clone check: install dependencies, reuse existing local settings and AWS credentials, start the dashboard, sign in, and view existing videos and analysis. Upload was previously verified in the working setup and was not repeated in the fresh clone.
- [x] Move the working project to `main` and push the cleaned history to GitHub; remove the local `dev` branch. GitHub has only `main`.

Exit: the repository is understandable and reproducible, with no secrets committed.
