import json
import logging
import os
import tempfile
import time
from pathlib import Path
from typing import Any, Dict

import boto3
from botocore.exceptions import BotoCoreError, ClientError
import google.generativeai as genai


logger = logging.getLogger()
logger.setLevel(logging.INFO)

_S3_CLIENT = boto3.client("s3")

GEMINI_MODEL = os.environ.get("GEMINI_MODEL", "models/gemini-2.5-pro")
OUTPUT_BUCKET = os.environ.get("OUTPUT_BUCKET")
OUTPUT_PREFIX = os.environ.get("OUTPUT_PREFIX", "analysis/")


def lambda_handler(event: Dict[str, Any], context: Any) -> Dict[str, Any]:
    """
    Entry point for S3-triggered Lambda invocation.
    Expects S3 PutObject notifications with a single record.
    Downloads the video, invokes Gemini for fall detection,
    and uploads the structured JSON payload back to S3.
    """
    logger.info("Received event: %s", json.dumps(event))

    try:
        record = event["Records"][0]
        bucket = record["s3"]["bucket"]["name"]
        key = record["s3"]["object"]["key"]
    except (KeyError, IndexError) as exc:
        logger.error("Malformed S3 event payload: %s", exc)
        raise

    download_dir = Path(tempfile.gettempdir())
    download_path = download_dir / Path(key).name
    logger.info("Downloading s3://%s/%s to %s", bucket, key, download_path)

    try:
        _S3_CLIENT.download_file(bucket, key, str(download_path))
    except (ClientError, BotoCoreError) as exc:
        logger.exception("Failed to download source object from S3")
        raise

    try:
        analysis = analyze_video_with_gemini(download_path)
    finally:
        if download_path.exists():
            download_path.unlink(missing_ok=True)

    target_bucket = OUTPUT_BUCKET or bucket
    target_key = build_output_key(key)
    upload_analysis_to_s3(analysis, target_bucket, target_key)

    logger.info("Analysis uploaded to s3://%s/%s", target_bucket, target_key)
    return {"status": "ok", "result_location": f"s3://{target_bucket}/{target_key}"}


def analyze_video_with_gemini(video_path: Path) -> Dict[str, Any]:
    """
    Uploads the video to Gemini, requests JSON response describing
    fall detection, and returns the parsed structure.
    """
    api_key = os.environ.get("GEMINI_API_KEY")
    if not api_key:
        raise RuntimeError("GEMINI_API_KEY environment variable is required")

    genai.configure(api_key=api_key)
    model = genai.GenerativeModel(GEMINI_MODEL)

    logger.info("Uploading %s to Gemini file API", video_path)
    uploaded_file = genai.upload_file(path=str(video_path))

    try:
        file_resource = wait_for_gemini_file(uploaded_file.name)

        prompt = (
            "You are an expert safety observer. Watch the provided video and "
            "determine if any person experiences a fall. Respond with JSON "
            "using keys timestamp (ISO8601 UTC string of earliest fall moment "
            "or null), falling (boolean indicating whether a fall occurs), and "
            "short_description (concise narrative <= 2 sentences). If no fall "
            "occurs, set falling to false and timestamp to null."
        )

        logger.info("Requesting Gemini analysis with model=%s", GEMINI_MODEL)
        response = model.generate_content(
            [file_resource, prompt],
            generation_config={
                "temperature": 0,
                "candidate_count": 1,
                "response_mime_type": "application/json",
            },
        )
    finally:
        try:
            genai.delete_file(uploaded_file.name)
        except Exception as exc:  # noqa: BLE001
            logger.warning("Failed to delete Gemini file resource %s: %s", uploaded_file.name, exc)

    logger.debug("Gemini raw response: %s", response.text)

    try:
        parsed = json.loads(response.text)
    except json.JSONDecodeError as exc:
        logger.error("Gemini response is not valid JSON: %s", exc)
        raise

    validate_output_schema(parsed)
    return parsed


def validate_output_schema(payload: Dict[str, Any]) -> None:
    """Basic validation to ensure Gemini response matches expected schema."""
    required_keys = {"timestamp", "falling", "short_description"}
    if not required_keys.issubset(payload):
        missing = required_keys - payload.keys()
        raise ValueError(f"Gemini response missing keys: {', '.join(sorted(missing))}")

    if payload["timestamp"] is not None and not isinstance(payload["timestamp"], str):
        raise TypeError("timestamp must be a string or null")
    if not isinstance(payload["falling"], bool):
        raise TypeError("falling must be a boolean")
    if not isinstance(payload["short_description"], str):
        raise TypeError("short_description must be a string")


def build_output_key(source_key: str) -> str:
    """
    Returns the destination object key for the analysis JSON.
    Example: videos/input.mp4 -> analysis/videos/input.json
    """
    prefix = OUTPUT_PREFIX or ""
    if prefix and not prefix.endswith("/"):
        prefix = f"{prefix}/"

    stem = Path(source_key).with_suffix("").as_posix()
    return f"{prefix}{stem}.json"


def upload_analysis_to_s3(payload: Dict[str, Any], bucket: str, key: str) -> None:
    """Serializes payload to JSON and uploads to S3 target location."""
    body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    try:
        _S3_CLIENT.put_object(
            Bucket=bucket,
            Key=key,
            Body=body,
            ContentType="application/json",
        )
    except (ClientError, BotoCoreError) as exc:
        logger.exception("Failed to upload analysis to s3://%s/%s", bucket, key)
        raise


def wait_for_gemini_file(file_name: str, *, timeout: int = 120, poll: float = 3.0) -> Any:
    """
    Polls Gemini until the uploaded file transitions to ACTIVE,
    returning the refreshed file resource.
    """
    deadline = time.time() + timeout
    while True:
        current = genai.get_file(file_name)
        state = getattr(current, "state", None)
        state_name = getattr(state, "name", None) if state else None

        if state_name == "ACTIVE":
            return current
        if state_name == "FAILED":
            raise RuntimeError(f"Gemini rejected uploaded file {file_name} with FAILED state")

        if time.time() >= deadline:
            raise TimeoutError(f"Gemini file {file_name} did not become ACTIVE within {timeout} seconds")

        logger.info("Waiting for Gemini file %s to become ACTIVE (current state: %s)", file_name, state_name)
        time.sleep(poll)
