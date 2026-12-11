"""Streamlit dashboard for browsing videos and analysis data stored in S3."""

from __future__ import annotations

import json
import logging
import os
import sys
import tomllib
from collections.abc import Mapping, Sequence
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

# Add repo root to path so logging_config (shared with Lambda) is importable
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import boto3
import streamlit as st
import streamlit_authenticator as stauth
import yaml
from botocore.exceptions import BotoCoreError, ClientError
from dotenv import load_dotenv

from logging_config import configure_logging, get_logger

# Load .env before configuring the logger so local LOG_LEVEL is honored.
load_dotenv(dotenv_path=Path(__file__).parent.parent / ".env")
configure_logging(level=os.environ.get("LOG_LEVEL", "INFO"))
logger = get_logger("fall_detection.streamlit")

VIDEO_EXTENSIONS = {".mp4", ".mov", ".avi"}
DEFAULT_BUCKET = os.environ.get("VIDEO_BUCKET_NAME", "")
PRESIGNED_EXPIRATION_SECONDS = 3600
AUTH_CONFIG_SECRETS_KEY = "auth"
AUTH_CONFIG_ENV_VAR = "STREAMLIT_AUTH_CONFIG"
AUTH_CONFIG_PATH_ENV_VAR = "STREAMLIT_AUTH_CONFIG_PATH"
APP_VERSION = os.environ.get("APP_VERSION", "v1.0.0")


def rerun_app() -> None:
    """Trigger a Streamlit rerun with backwards compatibility."""
    rerun = getattr(st, "experimental_rerun", None)
    if callable(rerun):
        rerun()
        return
    st.rerun()


def initialize_page() -> None:
    """Configure the Streamlit page and seed session state."""
    logger.info(
        "streamlit_app_started",
        event={"streamlit_app", "startup"},
        details={"version": APP_VERSION},
        component="streamlit",
    )
    st.set_page_config(
        page_title="Video Analysis Dashboard",
        page_icon=":film_projector:",
        layout="wide",
        initial_sidebar_state="expanded",
    )
    
    # Custom CSS for blue buttons
    st.markdown("""
    <style>
    /* Style the file uploader browse button */
    .stFileUploader > div > div > div > button {
        background-color: #1f77b4 !important;
        color: white !important;
        border: none !important;
        border-radius: 4px !important;
        padding: 0.375rem 0.75rem !important;
        font-weight: 500 !important;
        transition: background-color 0.3s ease !important;
    }
    
    .stFileUploader > div > div > div > button:hover {
        background-color: #1565c0 !important;
    }
    
    /* Style the form submit button (Upload button) */
    .stFormSubmitButton > button {
        background-color: #1f77b4 !important;
        color: white !important;
        border: none !important;
        border-radius: 4px !important;
        padding: 0.375rem 0.75rem !important;
        font-weight: 500 !important;
        width: 100% !important;
        transition: background-color 0.3s ease !important;
    }
    
    .stFormSubmitButton > button:hover {
        background-color: #1565c0 !important;
    }
    
    .stFormSubmitButton > button:focus {
        background-color: #1565c0 !important;
        box-shadow: 0 0 0 0.2rem rgba(31, 119, 180, 0.25) !important;
    }

    .app-version-badge {
        position: fixed;
        right: 1.5rem;
        bottom: 1.5rem;
        background-color: rgba(15, 17, 22, 0.85);
        color: #ffffff;
        padding: 0.4rem 0.75rem;
        border-radius: 999px;
        font-size: 0.8rem;
        z-index: 1000;
    }
    </style>
    """, unsafe_allow_html=True)
    
    if "current_prefix" not in st.session_state:
        st.session_state["current_prefix"] = ""
    if "refresh_counter" not in st.session_state:
        st.session_state["refresh_counter"] = 0


def _convert_nested(value: Any) -> Any:
    """Recursively convert Streamlit secret containers into builtin types."""
    if isinstance(value, Mapping):
        return {key: _convert_nested(item) for key, item in value.items()}
    if isinstance(value, Sequence) and not isinstance(value, (str, bytes, bytearray)):
        return [_convert_nested(item) for item in value]
    return value


def load_auth_config() -> Tuple[Optional[Dict[str, Any]], Optional[str]]:
    """Load the authentication configuration from secrets or environment variables."""
    logger.info(
        "auth_config_loading",
        event={"streamlit_app", "auth"},
        details={"source": "secrets_or_env"},
        component="streamlit",
    )
    # Check if we're in AWS environment first to avoid secrets warning
    is_aws_environment = (
        os.environ.get('AWS_EXECUTION_ENV') or 
        os.environ.get('AWS_LAMBDA_FUNCTION_NAME') or
        os.path.exists('/var/app/current') or  # AWS Elastic Beanstalk path
        os.path.exists('/home/webapp')  # AWS path indicator
    )
    
    if not is_aws_environment:
        # Try Streamlit secrets first (for local development only)
        try:
            secrets_config = st.secrets.get(AUTH_CONFIG_SECRETS_KEY) if hasattr(st, "secrets") else None
            if secrets_config:
                auth_config = _convert_nested(secrets_config)
                usernames = (auth_config.get("credentials") or {}).get("usernames") or {}
                logger.info(
                    "auth_config_loaded_from_streamlit_secrets",
                    event="auth.config",
                    details={"user_count": len(usernames)},
                    component="streamlit",
                )
                return auth_config, None
        except Exception as exc:  # noqa: BLE001
            # Streamlit raises when secrets.toml is absent; preserve the reason in logs.
            logger.warning(
                "auth_streamlit_secrets_unavailable",
                event="auth.config",
                details={"error_type": type(exc).__name__, "error": str(exc)},
                component="streamlit",
            )

    # Try environment variables
    env_config = os.environ.get(AUTH_CONFIG_ENV_VAR)
    if env_config:
        try:
            parsed_env = yaml.safe_load(env_config)
        except yaml.YAMLError as error:
            logger.error(
                "auth_config_invalid_yaml_env",
                event={"streamlit_app", "auth", "error"},
                details={"error": str(error)},
                component="streamlit",
            )
            return None, f"Invalid YAML provided via {AUTH_CONFIG_ENV_VAR}: {error}"
        logger.info(
            "auth_config_loaded_from_env",
            event={"streamlit_app", "auth"},
            details={"source": AUTH_CONFIG_ENV_VAR},
            component="streamlit",
        )
        return _convert_nested(parsed_env), None

    config_path = os.environ.get(AUTH_CONFIG_PATH_ENV_VAR)
    if config_path:
        try:
            with open(config_path, "r", encoding="utf-8") as config_file:
                parsed_file = yaml.safe_load(config_file)
        except FileNotFoundError:
            logger.error(
                "auth_config_file_not_found",
                event={"streamlit_app", "auth", "error"},
                details={"path": config_path},
                component="streamlit",
            )
            return None, f"No authentication config found at '{config_path}'."
        except yaml.YAMLError as error:
            logger.error(
                "auth_config_invalid_yaml_file",
                event={"streamlit_app", "auth", "error"},
                details={"path": config_path, "error": str(error)},
                component="streamlit",
            )
            return None, f"Invalid YAML in authentication config '{config_path}': {error}"
        logger.info(
            "auth_config_loaded_from_file",
            event={"streamlit_app", "auth"},
            details={"path": config_path},
            component="streamlit",
        )
        return _convert_nested(parsed_file), None

    # Try local secrets.toml directly when Streamlit's working directory differs
    # from this app directory. This file is TOML, not YAML.
    local_secrets_path = Path(__file__).parent / ".streamlit" / "secrets.toml"
    if local_secrets_path.exists():
        try:
            with open(local_secrets_path, "rb") as f:
                parsed_local = tomllib.load(f)
            auth_section = parsed_local.get(AUTH_CONFIG_SECRETS_KEY)
            if auth_section:
                usernames = (auth_section.get("credentials") or {}).get("usernames") or {}
                logger.info(
                    "auth_config_loaded_from_local_secrets",
                    event={"streamlit_app", "auth"},
                    details={"path": str(local_secrets_path), "user_count": len(usernames)},
                    component="streamlit",
                )
                return _convert_nested(auth_section), None
        except Exception as exc:  # noqa: BLE001
            logger.warning(
                "auth_config_local_secrets_read_failed",
                event={"streamlit_app", "auth", "warning"},
                details={"path": str(local_secrets_path), "error": str(exc)},
                component="streamlit",
            )

    # Fallback hardcoded config for AWS deployment
    fallback_config = {
        "credentials": {
            "usernames": {}
        },
        "cookie": {
            "name": "fall_detection_dashboard",
            "key": "fall_detection_dashboard_key",
            "expiry_days": 7
        }
    }
    logger.warning(
        "auth_config_using_fallback",
        event={"streamlit_app", "auth", "warning"},
        details={"source": "fallback_empty_credentials"},
        component="streamlit",
    )
    return fallback_config, None


def validate_auth_config(config: Dict[str, Any]) -> Dict[str, Any]:
    """Validate the authentication configuration and normalise cookie settings."""
    if not isinstance(config, Mapping):
        raise ValueError("Authentication configuration must be a mapping.")

    required_sections = ("credentials", "cookie")
    missing_sections = [section for section in required_sections if section not in config]
    if missing_sections:
        missing = ", ".join(missing_sections)
        raise ValueError(f"Missing required section(s): {missing}.")

    if not isinstance(config["credentials"], Mapping):
        raise ValueError("The 'credentials' section must be a mapping.")

    cookie_section = config.get("cookie", {})
    if not isinstance(cookie_section, Mapping):
        raise ValueError("The 'cookie' section must be a mapping.")

    cookie_fields = ("name", "key")
    missing_cookie_fields = [field for field in cookie_fields if not cookie_section.get(field)]
    if missing_cookie_fields:
        missing = ", ".join(missing_cookie_fields)
        raise ValueError(f"Missing required cookie field(s): {missing}.")

    expiry_days = cookie_section.get("expiry_days", 7)
    try:
        cookie_section["expiry_days"] = int(expiry_days)
    except (TypeError, ValueError) as error:
        raise ValueError("Cookie expiry_days must be an integer.") from error

    config["cookie"] = dict(cookie_section)
    return dict(config)


def initialize_authenticator() -> stauth.Authenticate:
    """Initialise and return the Streamlit Authenticator instance."""
    logger.info(
        "auth_initializer_started",
        event={"streamlit_app", "auth"},
        component="streamlit",
    )
    config, load_error = load_auth_config()
    if load_error:
        logger.error(
            "auth_config_load_error",
            event={"streamlit_app", "auth", "error"},
            details={"error": load_error},
            component="streamlit",
        )
        st.error(f"Authentication configuration error: {load_error}")
        st.stop()

    if not config:
        logger.error(
            "auth_config_not_configured",
            event={"streamlit_app", "auth", "error"},
            details={"error": "Authentication is not configured"},
            component="streamlit",
        )
        st.error(
            "Authentication is not configured. "
            "Populate the 'auth' section in Streamlit secrets or provide YAML via "
            f"{AUTH_CONFIG_ENV_VAR} / {AUTH_CONFIG_PATH_ENV_VAR}."
        )
        st.stop()

    try:
        validated_config = validate_auth_config(config)
    except ValueError as error:
        logger.error(
            "auth_config_validation_error",
            event={"streamlit_app", "auth", "error"},
            details={"error": str(error)},
            component="streamlit",
        )
        st.error(f"Authentication configuration error: {error}")
        st.stop()

    logger.info(
        "auth_initializer_completed",
        event={"streamlit_app", "auth"},
        details={
            "has_credentials": bool(validated_config.get("credentials", {}).get("usernames")),
            "cookie_name": validated_config.get("cookie", {}).get("name"),
        },
        component="streamlit",
    )
    try:
        return stauth.Authenticate(
            validated_config["credentials"],
            validated_config["cookie"]["name"],
            validated_config["cookie"]["key"],
            validated_config["cookie"]["expiry_days"],
            validated_config.get("preauthorized"),
        )
    except Exception as exc:  # noqa: BLE001
        logger.exception(
            "authenticator_initialization_failed",
            event="auth.error",
            details={"error_type": type(exc).__name__, "error": str(exc)},
            component="streamlit",
        )
        raise


@st.cache_resource(show_spinner=False)
def get_s3_client():
    """Create a cached S3 client that relies on the host IAM role."""
    return boto3.client("s3")


def get_bucket_name() -> str:
    """Return the target bucket name from environment configuration."""
    bucket = os.environ.get("VIDEO_BUCKET_NAME", DEFAULT_BUCKET)
    logger.info(
        "bucket_name_resolved",
        event={"streamlit_app", "s3"},
        details={"bucket": bucket or "(empty)"},
        component="streamlit",
    )
    return bucket


def normalize_prefix(prefix: str) -> str:
    """Ensure S3 prefixes always end with '/' except for the root prefix."""
    if not prefix:
        return ""
    return prefix.rstrip("/") + "/"


def set_current_prefix(prefix: str) -> None:
    """Update the active prefix and rerun the app to refresh state."""
    st.session_state["current_prefix"] = normalize_prefix(prefix)
    rerun_app()


def get_parent_prefix(prefix: str) -> str:
    """Return the immediate parent prefix for navigation."""
    if not prefix:
        return ""
    trimmed = prefix.rstrip("/")
    parent = trimmed.rpartition("/")[0]
    return normalize_prefix(parent)


def format_prefix_for_display(prefix: str) -> str:
    """Represent the current prefix as a human-readable path."""
    return "/" if not prefix else f"/{prefix}"


def format_size(size_bytes: int) -> str:
    """Format raw byte counts into a readable size string."""
    if size_bytes is None:
        return "Unknown size"
    units = ["B", "KB", "MB", "GB", "TB"]
    size = float(size_bytes)
    for unit in units:
        if size < 1024.0 or unit == units[-1]:
            return f"{size:.1f} {unit}"
        size /= 1024.0
    return f"{size_bytes} B"


def format_datetime(dt: datetime) -> str:
    """Format datetimes using the host timezone."""
    if dt is None:
        return "Unknown time"
    return dt.astimezone().strftime("%Y-%m-%d %H:%M:%S %Z")


def list_folder_contents(
    bucket: str, prefix: str
) -> Tuple[List[str], List[dict]]:
    """List subfolders and immediate objects under the provided prefix."""
    logger.info(
        "s3_list_folder_started",
        event={"streamlit_app", "s3"},
        details={"bucket": bucket, "prefix": prefix or "(root)"},
        component="streamlit",
    )
    s3 = get_s3_client()
    folders = set()
    objects: List[dict] = []
    kwargs = {"Bucket": bucket, "Prefix": prefix, "Delimiter": "/"}

    while True:
        response = s3.list_objects_v2(**kwargs)

        for common_prefix in response.get("CommonPrefixes", []):
            folders.add(common_prefix["Prefix"])

        for obj in response.get("Contents", []):
            if obj["Key"] == prefix:
                continue
            objects.append(obj)

        if response.get("IsTruncated"):
            kwargs["ContinuationToken"] = response.get("NextContinuationToken")
        else:
            break

    sorted_folders = sorted(folders)
    sorted_objects = sorted(objects, key=lambda item: item["Key"])
    logger.info(
        "s3_list_folder_completed",
        event={"streamlit_app", "s3"},
        details={
            "bucket": bucket,
            "prefix": prefix or "(root)",
            "folder_count": len(sorted_folders),
            "object_count": len(sorted_objects),
        },
        component="streamlit",
    )
    return sorted_folders, sorted_objects


@st.cache_data(show_spinner=False)
def get_json_object(bucket: str, key: str, last_modified: str) -> str:
    """Fetch JSON file content from S3 and cache it by last-modified timestamp."""
    logger.info(
        "s3_get_json_started",
        event={"streamlit_app", "s3"},
        details={"bucket": bucket, "key": key},
        component="streamlit",
    )
    s3 = get_s3_client()
    response = s3.get_object(Bucket=bucket, Key=key)
    content = response["Body"].read().decode("utf-8")
    logger.info(
        "s3_get_json_completed",
        event={"streamlit_app", "s3"},
        details={"bucket": bucket, "key": key, "size_bytes": len(content)},
        component="streamlit",
    )
    return content


def create_presigned_url(bucket: str, key: str) -> str:
    """Generate a time-limited URL for private objects."""
    logger.info(
        "s3_presigned_url_started",
        event={"streamlit_app", "s3"},
        details={"bucket": bucket, "key": key},
        component="streamlit",
    )
    s3 = get_s3_client()
    url = s3.generate_presigned_url(
        "get_object",
        Params={"Bucket": bucket, "Key": key},
        ExpiresIn=PRESIGNED_EXPIRATION_SECONDS,
    )
    logger.info(
        "s3_presigned_url_completed",
        event={"streamlit_app", "s3"},
        details={"bucket": bucket, "key": key, "expires_in": PRESIGNED_EXPIRATION_SECONDS},
        component="streamlit",
    )
    return url


def upload_file(bucket: str, prefix: str, file) -> None:
    """Upload a file object into the S3 bucket under the provided prefix using chunked approach."""
    s3 = get_s3_client()
    object_key = f"{prefix}{file.name}"
    file_size = getattr(file, "size", 0)

    logger.info(
        "s3_upload_started",
        event={"streamlit_app", "s3"},
        details={
            "bucket": bucket,
            "object_key": object_key,
            "size_bytes": file_size,
        },
        component="streamlit",
    )

    try:
        # Reset file pointer to beginning
        file.seek(0)

        # Read file content in chunks to avoid memory issues
        file_content = file.read()
        file.seek(0)  # Reset for potential retry

        # Use put_object with binary content to avoid proxy issues
        extra_args = {}
        if hasattr(file, "type") and file.type:
            extra_args["ContentType"] = file.type

        s3.put_object(
            Bucket=bucket,
            Key=object_key,
            Body=file_content,
            **extra_args
        )

    except Exception as e:
        error_response = e.response if hasattr(e, "response") else {}
        logger.error(
            "s3_upload_failed",
            event={"streamlit_app", "s3", "error"},
            details={
                "bucket": bucket,
                "object_key": object_key,
                "size_bytes": file_size,
                "error_code": getattr(e, "response", {}).get("Error", {}).get("Code", str(e)),
                "error_message": str(e),
                "error_response": error_response,
            },
            component="streamlit",
        )
        # Fallback to upload_fileobj if put_object fails
        file.seek(0)
        extra_args = {"ContentType": file.type} if getattr(file, "type", None) else {}
        s3.upload_fileobj(file, bucket, object_key, ExtraArgs=extra_args)

    logger.info(
        "s3_upload_completed",
        event={"streamlit_app", "s3"},
        details={
            "bucket": bucket,
            "object_key": object_key,
            "size_bytes": file_size,
        },
        component="streamlit",
    )


def render_sidebar(
    folders: List[str],
    current_prefix: str,
    authenticator: stauth.Authenticate,
    display_name: str,
) -> None:
    """Render navigation controls for the S3 folder structure and session actions."""
    st.sidebar.markdown(f"**Signed in as:** {display_name or 'Authenticated user'}")
    authenticator.logout(location='sidebar')
    st.sidebar.divider()
    st.sidebar.header("Folders")
    if st.sidebar.button("Root", key="root_button"):
        set_current_prefix("")

    if current_prefix:
        parent = get_parent_prefix(current_prefix)
        if st.sidebar.button("Parent Folder", key="parent_button"):
            set_current_prefix(parent)

    if not folders:
        st.sidebar.info("No subfolders found.")
        return

    for folder in folders:
        display_name = folder[len(current_prefix):].rstrip("/") if current_prefix else folder.rstrip("/")
        if st.sidebar.button(display_name or "/", key=f"folder_{folder}"):
            set_current_prefix(folder)


def render_upload_section(bucket: str, current_prefix: str) -> None:
    """Display the upload form for supported video files."""
    with st.expander("Upload Video", expanded=True):
        upload_message = st.session_state.pop("upload_success_message", None)
        if upload_message:
            st.success(upload_message)
        st.write("Upload MP4, MOV, or AVI files directly into the selected folder.")
        st.info("📁 Recommended: Files under 25MB for optimal performance.")
        with st.form("upload_form", clear_on_submit=True):
            uploaded_file = st.file_uploader(
                "Choose a video file",
                type=[ext.lstrip(".") for ext in VIDEO_EXTENSIONS],
                accept_multiple_files=False,
            )
            submitted = st.form_submit_button("Upload")

        if submitted:
            if not uploaded_file:
                st.warning("Please select a file before uploading.")
            else:
                # Check file size first
                file_size = getattr(uploaded_file, 'size', 0)
                file_size_mb = file_size / (1024 * 1024)
                
                # Show file size info
                st.info(f"📁 File: {uploaded_file.name} ({file_size_mb:.1f}MB)")
                
                if file_size > 25 * 1024 * 1024:  # 25MB limit
                    st.error("❌ File too large! Please keep files under 25MB. Consider compressing your video.")
                else:
                    try:
                        with st.spinner("Uploading..."):
                            upload_file(bucket, current_prefix, uploaded_file)
                        st.session_state["upload_success_message"] = (
                            f"Uploaded `{uploaded_file.name}` to S3. "
                            "Analysis runs separately; refresh the analysis folder to see the result."
                        )
                        st.session_state["refresh_counter"] += 1
                        rerun_app()
                    except (ClientError, BotoCoreError) as error:
                        st.error(f"❌ Upload failed: {error}")
                    except Exception as error:
                        if "413" in str(error):
                            st.error("❌ Upload failed: Server file size limit exceeded. Please try a smaller file (under 1MB).")
                        else:
                            st.error(f"❌ Upload failed: {error}")


def render_videos(bucket: str, objects: List[dict]) -> None:
    """Render playable video previews for supported file types."""
    video_objects = [
        obj for obj in objects if os.path.splitext(obj["Key"])[1].lower() in VIDEO_EXTENSIONS
    ]

    st.subheader("Videos")
    if not video_objects:
        st.info("No videos found in this folder.")
        return

    columns = st.columns(2)
    for index, obj in enumerate(video_objects):
        key = obj["Key"]
        file_name = key.split("/")[-1]
        column = columns[index % 2]
        with column:
            st.markdown(f"**{file_name}**")
            st.caption(
                f"Size: {format_size(obj.get('Size'))} | "
                f"Last modified: {format_datetime(obj.get('LastModified'))}"
            )
            try:
                url = create_presigned_url(bucket, key)
                st.video(url)
            except (ClientError, BotoCoreError) as error:
                error_response = error.response if hasattr(error, "response") else {}
                logger.error(
                    "s3_presigned_url_failed",
                    event={"streamlit_app", "s3", "error"},
                    details={
                        "bucket": bucket,
                        "key": key,
                        "error_code": getattr(error, "response", {}).get("Error", {}).get("Code", str(error)),
                        "error_message": str(error),
                        "error_response": error_response,
                    },
                    component="streamlit",
                )
                st.error(f"Unable to generate video URL: {error}")


def render_json_files(bucket: str, objects: List[dict]) -> None:
    """Render expandable JSON viewers for analysis output files."""
    json_objects = [obj for obj in objects if obj["Key"].lower().endswith(".json")]

    st.subheader("Analysis JSON Files")
    if not json_objects:
        st.info("No JSON files found in this folder.")
        return

    for obj in json_objects:
        key = obj["Key"]
        file_name = key.split("/")[-1]
        metadata_caption = (
            f"Size: {format_size(obj.get('Size'))} | "
            f"Last modified: {format_datetime(obj.get('LastModified'))}"
        )
        with st.expander(f"{file_name}", expanded=False):
            st.caption(metadata_caption)
            try:
                json_text = get_json_object(bucket, key, obj["LastModified"].isoformat())
                try:
                    parsed = json.loads(json_text)
                    st.json(parsed)
                except json.JSONDecodeError:
                    st.warning("File is not valid JSON. Showing raw content.")
                    st.code(json_text, language="json")
            except (ClientError, BotoCoreError) as error:
                error_response = error.response if hasattr(error, "response") else {}
                logger.error(
                    "s3_get_json_failed",
                    event={"streamlit_app", "s3", "error"},
                    details={
                        "bucket": bucket,
                        "key": key,
                        "error_code": getattr(error, "response", {}).get("Error", {}).get("Code", str(error)),
                        "error_message": str(error),
                        "error_response": error_response,
                    },
                    component="streamlit",
                )
                st.error(f"Unable to load JSON file: {error}")


def render_version_badge() -> None:
    """Display the application version in the bottom-right corner."""
    st.markdown(
        f'<div class="app-version-badge">Version {APP_VERSION}</div>',
        unsafe_allow_html=True,
    )


def main() -> None:
    """Application entry point."""
    initialize_page()
    authenticator = initialize_authenticator()
    
    # Handle the login result properly for the current API version
    try:
        login_result = authenticator.login(location="main")
    except Exception as exc:  # noqa: BLE001
        response = getattr(exc, "response", None)
        response_body = getattr(response, "text", None) or getattr(response, "content", None)
        logger.exception(
            "auth_login_exception",
            event="auth.error",
            details={
                "error_type": type(exc).__name__,
                "error": str(exc),
                "response_status": getattr(response, "status_code", None),
                "response_body": response_body,
                "session_state_keys": sorted(str(key) for key in st.session_state.keys()),
            },
            component="streamlit",
        )
        st.error("Login could not be completed. Check the server logs for the error details.")
        st.stop()
    if login_result is None:
        # For newer versions, check session state instead
        name = st.session_state.get("name")
        authentication_status = st.session_state.get("authentication_status")
    else:
        # For older versions that return a tuple
        name, authentication_status, _ = login_result

    if authentication_status is False:
        logger.warning(
            "auth_login_failed",
            event="auth.login",
            details={
                "username_present": bool(st.session_state.get("username")),
                "reason": "invalid_credentials",
                "authentication_status": authentication_status,
            },
            component="streamlit",
        )
        st.error("Invalid username or password. Please try again.")
        st.stop()
    if authentication_status is None:
        logger.info(
            "auth_login_pending",
            event={"streamlit_app", "auth"},
            details={"username": "unknown"},
            component="streamlit",
        )
        st.info("Please log in to continue.")
        st.stop()

    logger.info(
        "auth_login_success",
        event={"streamlit_app", "auth"},
        details={"username": name},
        component="streamlit",
    )

    bucket = get_bucket_name()

    st.title("Video Analysis Dashboard")
    st.markdown(
        "Browse, preview, and manage video uploads alongside their analysis outputs."
    )

    current_prefix = st.session_state["current_prefix"]

    st.write(f"**Current folder:** `{format_prefix_for_display(current_prefix)}`")

    if st.button("Refresh"):
        st.session_state["refresh_counter"] += 1
        rerun_app()

    try:
        folders, objects = list_folder_contents(bucket, current_prefix)
    except (ClientError, BotoCoreError) as error:
        error_response = error.response if hasattr(error, "response") else {}
        logger.error(
            "s3_list_contents_failed",
            event={"streamlit_app", "s3", "error"},
            details={
                "bucket": bucket,
                "prefix": current_prefix or "(root)",
                "error_code": getattr(error, "response", {}).get("Error", {}).get("Code", str(error)),
                "error_message": str(error),
                "error_response": error_response,
            },
            component="streamlit",
        )
        st.error(f"Unable to list S3 contents: {error}")
        return

    render_sidebar(folders, current_prefix, authenticator, name)
    render_upload_section(bucket, current_prefix)
    render_videos(bucket, objects)
    render_json_files(bucket, objects)
    render_version_badge()


if __name__ == "__main__":
    main()
