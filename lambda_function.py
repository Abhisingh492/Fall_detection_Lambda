import json
import logging
import os
import tempfile
import time
from pathlib import Path
from typing import Any, Dict, Optional

import boto3
from botocore.exceptions import BotoCoreError, ClientError
from google import genai

from logging_config import configure_logging, get_logger

configure_logging(level=os.environ.get("LOG_LEVEL", "INFO"))
logger = get_logger("fall_detection.lambda")

_GEMINI_CLIENT: Optional[genai.Client] = None

_S3_CLIENT = boto3.client("s3", region_name=os.environ.get("AWS_REGION"))
_CLOUDWATCH_CLIENT = boto3.client("cloudwatch", region_name=os.environ.get("AWS_REGION"))

GEMINI_MODEL = os.environ.get("GEMINI_MODEL", "models/gemini-3.5-flash-lite")
OUTPUT_BUCKET = os.environ.get("OUTPUT_BUCKET")
OUTPUT_PREFIX = os.environ.get("OUTPUT_PREFIX", "analysis/")
GEMINI_MAX_ATTEMPTS = int(os.environ.get("GEMINI_MAX_ATTEMPTS", "3"))
GEMINI_RETRY_BASE_DELAY = float(os.environ.get("GEMINI_RETRY_BASE_DELAY", "2.0"))
METRICS_NAMESPACE = os.environ.get("METRICS_NAMESPACE", "FallDetection")
PROVIDER_NAME = os.environ.get("PROVIDER_NAME", "gemini")


def _get_gemini_client() -> genai.Client:
    """Lazy-initialise the Gemini client using the API key from the environment."""
    global _GEMINI_CLIENT
    if _GEMINI_CLIENT is None:
        api_key = os.environ.get("GEMINI_API_KEY")
        if not api_key:
            raise RuntimeError("GEMINI_API_KEY environment variable is required")
        _GEMINI_CLIENT = genai.Client(api_key=api_key)
    return _GEMINI_CLIENT


def lambda_handler(event: Dict[str, Any], context: Any) -> Dict[str, Any]:
    """
    Entry point for S3-triggered Lambda invocation.
    Expects S3 PutObject notifications with a single record.
    Downloads the video, invokes Gemini for fall detection,
    and uploads the structured JSON payload back to S3.
    """
    logger.info(
        "lambda_invocation_started",
        event={"lambda_handler"},
        details={
            "event_type": "s3_put_object",
            "request_id": getattr(context, "aws_request_id", None),
            "function_name": getattr(context, "function_name", None),
        },
        component="lambda",
    )

    try:
        record = event["Records"][0]
        bucket = record["s3"]["bucket"]["name"]
        key = record["s3"]["object"]["key"]
    except (KeyError, IndexError) as exc:
        logger.error(
            "malformed_s3_event",
            event={"lambda_handler"},
            details={"error": str(exc), "event": event},
            component="lambda",
        )
        raise

    logger.info(
        "s3_event_parsed",
        event={"lambda_handler"},
        details={"source_bucket": bucket, "source_key": key},
        component="lambda",
    )

    download_dir = Path(tempfile.gettempdir())
    download_path = download_dir / Path(key).name
    logger.info(
        "downloading_video_from_s3",
        event={"lambda_handler", "s3_download"},
        details={
            "source_bucket": bucket,
            "source_key": key,
            "local_path": str(download_path),
        },
        component="lambda",
    )

    try:
        _S3_CLIENT.download_file(bucket, key, str(download_path))
    except (ClientError, BotoCoreError) as exc:
        error_response = exc.response if hasattr(exc, "response") else {}
        logger.error(
            "s3_download_failed",
            event={"lambda_handler", "s3_download", "error"},
            details={
                "source_bucket": bucket,
                "source_key": key,
                "error_code": getattr(exc, "response", {}).get("Error", {}).get("Code", str(exc)),
                "error_message": str(exc),
                "error_response": error_response,
            },
            component="lambda",
        )
        raise

    try:
        analysis = analyze_video_with_gemini(download_path)
    finally:
        if download_path.exists():
            download_path.unlink(missing_ok=True)
            logger.debug(
                "temp_file_cleaned",
                event={"lambda_handler", "cleanup"},
                details={"temp_path": str(download_path)},
                component="lambda",
            )

    target_bucket = OUTPUT_BUCKET or bucket
    target_key = build_output_key(key)
    upload_analysis_to_s3(analysis, target_bucket, target_key)

    logger.info(
        "analysis_uploaded_to_s3",
        event={"lambda_handler", "s3_upload"},
        details={
            "target_bucket": target_bucket,
            "target_key": target_key,
            "fall_detected": analysis.get("fall"),
            "fakefall": analysis.get("fakefall"),
        },
        component="lambda",
    )

    return {
        "status": "ok",
        "result_location": f"s3://{target_bucket}/{target_key}",
    }


def analyze_video_with_gemini(video_path: Path) -> Dict[str, Any]:
    """
    Uploads the video to Gemini, requests JSON response describing
    fall detection, and returns the parsed structure.
    """
    client = _get_gemini_client()

    logger.info(
        "gemini_upload_started",
        event={"analyze_video_with_gemini", "gemini_upload"},
        details={"video_path": str(video_path), "model": GEMINI_MODEL},
        component="lambda",
    )
    uploaded_file = client.files.upload(file=str(video_path))

    latency_ms: Optional[float] = None
    token_count_total: Optional[int] = None

    try:
        file_resource = wait_for_gemini_file(client, uploaded_file.name)

        prompt = (
            "You are an expert safety observer. Watch the provided video carefully. "
            "Respond with exactly one JSON object (no array wrapper) containing the keys "
            "\"Timestamp\", \"fall\", \"fakefall\", \"objects_present\", and \"description\". "
            "\"Timestamp\" must be an ISO 8601 UTC timestamp string representing the earliest "
            "moment a fall occurs, or null if no fall happens. "
            "\"fall\" must be true only when a person experiences an unintended fall; otherwise false. "
            "\"fakefall\" must be true only when any fall appears staged or intentionally acted. "
            "\"objects_present\" must be a comma-separated string listing every distinct person or object visible. "
            "\"description\" must summarize the entire video in two to three sentences. "
            "Do not include confidence or latency in the response and return only the JSON object."
        )

        generation_contents: list[Any] = [file_resource, prompt]
        try:
            token_counter = client.models.count_tokens(
                model=GEMINI_MODEL,
                contents=generation_contents,
            )
            token_count_total = getattr(token_counter, "total_tokens", None)
        except Exception as exc:  # noqa: BLE001
            logger.warning(
                "gemini_count_tokens_failed",
                event={"analyze_video_with_gemini", "gemini_count_tokens", "warning"},
                details={
                    "error": str(exc),
                    "error_type": exc.__class__.__name__,
                },
                component="lambda",
            )

        logger.info(
            "gemini_generate_content_started",
            event={"analyze_video_with_gemini", "gemini_inference"},
            details={"model": GEMINI_MODEL},
            component="lambda",
        )
        start_time = time.perf_counter()
        response = _call_gemini_with_retries(
            client,
            generation_contents,
        )
        latency_ms = (time.perf_counter() - start_time) * 1000.0
        start_time = time.perf_counter()
        response = _call_gemini_with_retries(
            client,
            generation_contents,
        )
        latency_ms = (time.perf_counter() - start_time) * 1000.0
    finally:
        try:
            client.files.delete(name=uploaded_file.name)
        except Exception as exc:  # noqa: BLE001
            logger.warning(
                "gemini_file_delete_failed",
                event={"analyze_video_with_gemini", "gemini_cleanup", "warning"},
                details={
                    "file_name": uploaded_file.name,
                    "error": str(exc),
                },
                component="lambda",
            )

    logger.debug(
        "gemini_raw_response",
        event={"analyze_video_with_gemini", "gemini_inference"},
        details={"raw_response": response.text[:500]},
        component="lambda",
    )

    try:
        parsed = json.loads(response.text)
    except json.JSONDecodeError as exc:
        logger.error(
            "gemini_invalid_json_response",
            event={"analyze_video_with_gemini", "gemini_inference", "error"},
            details={"error": str(exc), "raw_response": response.text[:500]},
            component="lambda",
        )
        raise

    usage_metadata = getattr(response, "usage_metadata", None)
    prompt_tokens = getattr(usage_metadata, "prompt_token_count", None) if usage_metadata else None
    response_tokens = (
        getattr(usage_metadata, "candidates_token_count", None) if usage_metadata else None
    )
    total_tokens = getattr(usage_metadata, "total_token_count", None) if usage_metadata else None
    if total_tokens is None:
        total_tokens = token_count_total

    validate_output_schema(parsed)
    fall_detected = bool(parsed["fall"])
    confidence_percent = 100.0 if fall_detected else 0.0
    latency_value = float(latency_ms) if latency_ms is not None else None
    result_payload = {
        "Timestamp": parsed["Timestamp"],
        "fall": fall_detected,
        "fakefall": bool(parsed["fakefall"]),
        "objects_present": parsed["objects_present"].strip(),
        "confidence": confidence_percent,
        "latency": latency_value,
        "description": parsed["description"].strip(),
    }

    logger.info(
        "gemini_analysis_completed",
        event={"analyze_video_with_gemini", "gemini_inference"},
        details={
            "fall_detected": fall_detected,
            "fakefall": bool(parsed["fakefall"]),
            "objects_present": parsed["objects_present"].strip(),
            "timestamp": parsed["Timestamp"],
            "latency_ms": latency_value,
            "prompt_tokens": prompt_tokens,
            "response_tokens": response_tokens,
            "total_tokens": total_tokens,
        },
        component="lambda",
    )

    publish_provider_metrics(
        provider=PROVIDER_NAME,
        model=GEMINI_MODEL,
        latency_ms=latency_ms,
        confidence=1.0 if fall_detected else 0.0,
        prompt_tokens=prompt_tokens,
        response_tokens=response_tokens,
        total_tokens=total_tokens,
        count_tokens_total=token_count_total,
    )

    return result_payload

def _call_gemini_with_retries(client: genai.Client, contents: list[Any]) -> Any:
    """
    Invokes Gemini generate_content with simple exponential backoff handling
    for transient server-side failures.
    """
    from google.genai.errors import APIError, ServerError

    _RETRYABLE_GEMINI_ERRORS = (APIError, ServerError)

    for attempt in range(1, GEMINI_MAX_ATTEMPTS + 1):
        try:
            return client.models.generate_content(
                model=GEMINI_MODEL,
                contents=contents,
                config={
                    "temperature": 0,
                    "candidate_count": 1,
                    "response_mime_type": "application/json",
                },
            )
        except _RETRYABLE_GEMINI_ERRORS as exc:
            if attempt == GEMINI_MAX_ATTEMPTS:
                logger.error(
                    "gemini_generate_content_failed_after_retries",
                    event={"analyze_video_with_gemini", "gemini_inference", "error"},
                    details={
                        "attempt": attempt,
                        "max_attempts": GEMINI_MAX_ATTEMPTS,
                        "error": str(exc),
                        "error_type": exc.__class__.__name__,
                        "gemini_status_code": getattr(getattr(exc, "response", None), "status_code", None) if hasattr(exc, "response") else None,
                        "gemini_error_message": getattr(getattr(exc, "response", None), "text", str(exc)) if hasattr(exc, "response") else str(exc),
                    },
                    component="lambda",
                )
                raise

            delay = GEMINI_RETRY_BASE_DELAY * (2 ** (attempt - 1))
            logger.warning(
                "gemini_generate_content_retry",
                event={"analyze_video_with_gemini", "gemini_inference", "warning"},
                details={
                    "attempt": attempt,
                    "max_attempts": GEMINI_MAX_ATTEMPTS,
                    "error": exc.__class__.__name__,
                    "retry_in_seconds": delay,
                    "gemini_status_code": getattr(getattr(exc, "response", None), "status_code", None) if hasattr(exc, "response") else None,
                    "gemini_error_message": getattr(getattr(exc, "response", None), "text", str(exc)) if hasattr(exc, "response") else str(exc),
                },
                component="lambda",
            )
            time.sleep(delay)


def validate_output_schema(payload: Dict[str, Any]) -> None:
    """Basic validation to ensure Gemini response matches expected schema."""
    required_keys = {"Timestamp", "fall", "fakefall", "objects_present", "description"}
    if not required_keys.issubset(payload):
        missing = required_keys - payload.keys()
        raise ValueError(f"Gemini response missing keys: {', '.join(sorted(missing))}")

    if payload["Timestamp"] is not None and not isinstance(payload["Timestamp"], str):
        raise TypeError("Timestamp must be a string or null")
    if not isinstance(payload["fall"], bool):
        raise TypeError("fall must be a boolean")
    if not isinstance(payload["fakefall"], bool):
        raise TypeError("fakefall must be a boolean")
    if not isinstance(payload["objects_present"], str):
        raise TypeError("objects_present must be a string")
    if not isinstance(payload["description"], str):
        raise TypeError("description must be a string")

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
        logger.exception(
            "s3_upload_analysis_failed",
            event={"lambda_handler", "s3_upload", "error"},
            details={
                "bucket": bucket,
                "key": key,
                "error": str(exc),
            },
            component="lambda",
        )
        raise


def wait_for_gemini_file(
    client: genai.Client,
    file_name: str,
    *,
    timeout: int = 120,
    poll: float = 3.0,
) -> Any:
    """
    Polls Gemini until the uploaded file transitions to ACTIVE,
    returning the refreshed file resource.
    """
    deadline = time.time() + timeout
    while True:
        current = client.files.get(name=file_name)
        state = getattr(current, "state", None)
        state_name = getattr(state, "name", None) if state else None

        if state_name == "ACTIVE":
            return current
        if state_name == "FAILED":
            raise RuntimeError(f"Gemini rejected uploaded file {file_name} with FAILED state")

        if time.time() >= deadline:
            raise TimeoutError(f"Gemini file {file_name} did not become ACTIVE within {timeout} seconds")

        logger.info(
            "gemini_file_waiting",
            event={"analyze_video_with_gemini", "gemini_upload"},
            details={
                "file_name": file_name,
                "current_state": state_name,
            },
            component="lambda",
        )
        time.sleep(poll)

def publish_provider_metrics(
    *,
    provider: str,
    model: str,
    latency_ms: Optional[float],
    confidence: Optional[float],
    prompt_tokens: Optional[int],
    response_tokens: Optional[int],
    total_tokens: Optional[int],
    count_tokens_total: Optional[int],
) -> None:
    """Sends inference metrics to CloudWatch; tolerates transient failures."""
    metric_data: list[Dict[str, Any]] = []
    dimensions = [
        {"Name": "Provider", "Value": provider},
        {"Name": "Model", "Value": model},
    ]

    if latency_ms is not None:
        metric_data.append(
            {
                "MetricName": "InferenceLatency",
                "Dimensions": dimensions,
                "Unit": "Milliseconds",
                "Value": float(latency_ms),
            }
        )

    if confidence is not None:
        metric_data.append(
            {
                "MetricName": "ResponseConfidence",
                "Dimensions": dimensions,
                "Unit": "None",
                "Value": float(confidence),
            }
        )

    if prompt_tokens is not None:
        metric_data.append(
            {
                "MetricName": "PromptTokens",
                "Dimensions": dimensions,
                "Unit": "Count",
                "Value": float(prompt_tokens),
            }
        )

    if response_tokens is not None:
        metric_data.append(
            {
                "MetricName": "ResponseTokens",
                "Dimensions": dimensions,
                "Unit": "Count",
                "Value": float(response_tokens),
            }
        )

    if total_tokens is not None:
        metric_data.append(
            {
                "MetricName": "TotalTokens",
                "Dimensions": dimensions,
                "Unit": "Count",
                "Value": float(total_tokens),
            }
        )

    if count_tokens_total is not None:
        metric_data.append(
            {
                "MetricName": "CountTokensTotal",
                "Dimensions": dimensions,
                "Unit": "Count",
                "Value": float(count_tokens_total),
            }
        )

    if not metric_data:
        return

    try:
        _CLOUDWATCH_CLIENT.put_metric_data(
            Namespace=METRICS_NAMESPACE,
            MetricData=metric_data,
        )
    except Exception as exc:  # noqa: BLE001
        logger.warning(
            "cloudwatch_metrics_publish_failed",
            event={"lambda_handler", "cloudwatch_metrics", "warning"},
            details={"error": str(exc)},
            component="lambda",
        )
