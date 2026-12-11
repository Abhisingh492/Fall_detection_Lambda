"""Local unit test harness for the fall-detection Lambda logic.

Loads credentials from .env, calls analyze_video_with_gemini() directly on a
local video file, and validates the output schema against the expected keys:

    Timestamp, fall, fakefall, objects_present, description

Usage:
    python test_lambda_local.py [path/to/test_video.mp4]

If no video path is provided, the script only verifies environment loading
and imports (dry-run mode). A real video file is required to exercise the
Gemini API call.
"""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path

from dotenv import load_dotenv

# Load .env before importing lambda_function so env vars are available.
load_dotenv()

API_KEY = os.environ.get("GEMINI_API_KEY")
if API_KEY:
    masked = f"{API_KEY[:4]}...{API_KEY[-4:]}" if len(API_KEY) > 8 else "***"
    print(f"🔑 Using API key (masked): {masked}")
else:
    print("❌ GEMINI_API_KEY not found in environment")

from lambda_function import (  # noqa: E402  (import after load_dotenv)
    analyze_video_with_gemini,
    validate_output_schema,
)

EXPECTED_KEYS = {"Timestamp", "fall", "fakefall", "objects_present", "description"}


def validate_output(result: dict) -> list[str]:
    """Validate the Gemini analysis result against the expected schema.

    Returns a list of human-readable error messages (empty if valid).
    """
    errors: list[str] = []

    # Top-level key check
    missing = EXPECTED_KEYS - result.keys()
    if missing:
        errors.append(f"Missing keys: {', '.join(sorted(missing))}")
        return errors  # can't go deeper without the keys

    # Type checks
    if result["Timestamp"] is not None and not isinstance(result["Timestamp"], str):
        errors.append("Timestamp must be a string or null")
    if not isinstance(result["fall"], bool):
        errors.append("fall must be a boolean")
    if not isinstance(result["fakefall"], bool):
        errors.append("fakefall must be a boolean")
    if not isinstance(result["objects_present"], str):
        errors.append("objects_present must be a string")
    if not isinstance(result["description"], str):
        errors.append("description must be a string")

    # Content sanity checks
    if not result["objects_present"].strip():
        errors.append("objects_present should not be empty")
    if not result["description"].strip():
        errors.append("description should not be empty")

    # Business-logic sanity: a real fall should not typically be flagged fakefall
    if result["fall"] and result["fakefall"]:
        errors.append("fall=true and fakefall=true simultaneously (unexpected)")

    return errors


def main(argv: list[str] | None = None) -> int:
    argv = argv if argv is not None else sys.argv[1:]

    # --- Environment checks -------------------------------------------------
    api_key = os.environ.get("GEMINI_API_KEY")
    if not api_key or api_key == "your_google_ai_studio_key":
        print("❌ GEMINI_API_KEY is not set in .env (still has placeholder value).")
        print("   Edit .env with your Google AI Studio API key and re-run.")
        return 1

    if not os.environ.get("GEMINI_MODEL", "").strip():
        print("❌ GEMINI_MODEL is not set in .env or the environment.")
        return 1

    print("✅ Environment loaded from .env")
    print(f"   GEMINI_MODEL     = {os.environ.get('GEMINI_MODEL')}")
    print(f"   OUTPUT_BUCKET    = {os.environ.get('OUTPUT_BUCKET', '(same as input)')}")
    print(f"   OUTPUT_PREFIX    = {os.environ.get('OUTPUT_PREFIX', 'analysis/')}")

    # --- Dry-run mode (no video provided) -----------------------------------
    if not argv:
        print("\nℹ️  No video path provided — dry-run mode complete.")
        print("   Run: python test_lambda_local.py path/to/video.mp4")
        return 0

    video_path = Path(argv[0])
    if not video_path.exists():
        print(f"❌ Video file not found: {video_path}")
        return 1

    print(f"\n🎬 Processing video: {video_path}")
    print(f"   Size: {video_path.stat().st_size / (1024 * 1024):.2f} MB")

    if video_path.stat().st_size > 25 * 1024 * 1024:
        print("⚠️  Warning: file exceeds 25MB — Gemini may reject it.")

    # --- Call Gemini analysis ----------------------------------------------
    try:
        result = analyze_video_with_gemini(video_path)
    except Exception as exc:  # noqa: BLE001 — surface any error to the user
        print(f"\n❌ analyze_video_with_gemini raised an error: {type(exc).__name__}: {exc}")
        return 1

    print("\n✅ Gemini analysis completed")
    print("\n📋 Parsed result:")
    print(json.dumps(result, indent=2, ensure_ascii=False))

    # --- Schema validation --------------------------------------------------
    errors = validate_output(result)
    if errors:
        print("\n❌ Schema validation failed:")
        for err in errors:
            print(f"   - {err}")
        return 1

    print("\n✅ Schema validation passed — all required keys present with correct types")

    # --- Result interpretation ----------------------------------------------
    print("\n🔍 Interpretation:")
    print(f"   Fall detected : {result['fall']}")
    print(f"   Fake fall     : {result['fakefall']}")
    print(f"   Objects       : {result['objects_present']}")
    print(f"   Timestamp     : {result['Timestamp']}")
    print(f"   Description   : {result['description']}")

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
