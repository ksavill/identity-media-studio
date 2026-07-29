"""Optional C2PA Content Credentials embedding with mandatory post-sign validation."""

import asyncio
import hashlib
import json
import shutil
import uuid
from dataclasses import dataclass
from pathlib import Path

from studio.core.config import Settings


class ContentCredentialError(RuntimeError):
    pass


@dataclass(frozen=True)
class ContentCredentialResult:
    path: Path
    metadata: dict | None


async def _run_tool(settings: Settings, args: list[str]) -> bytes:
    try:
        process = await asyncio.create_subprocess_exec(
            settings.c2patool_path,
            *args,
            stdin=asyncio.subprocess.DEVNULL,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
    except FileNotFoundError:
        raise ContentCredentialError(
            f"c2patool executable {settings.c2patool_path!r} was not found"
        ) from None
    try:
        stdout, stderr = await asyncio.wait_for(
            process.communicate(),
            timeout=settings.decoder_timeout_seconds,
        )
    except TimeoutError:
        process.kill()
        await process.wait()
        raise ContentCredentialError("c2patool timed out") from None
    if process.returncode != 0:
        raise ContentCredentialError(
            f"c2patool failed ({process.returncode}): {stderr.decode(errors='replace')[:2000]}"
        )
    if len(stdout) > settings.decoder_max_probe_bytes:
        raise ContentCredentialError("c2patool validation report exceeded the configured limit")
    return stdout


def _public_claim(internal_manifest: dict, provenance_id: str) -> dict:
    material = json.dumps(
        internal_manifest,
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
    ).encode()
    return {
        "schema": "identity-media-studio.public-provenance.v1",
        "provenance_id": provenance_id,
        "transformation": str(internal_manifest.get("schema") or "unknown"),
        "internal_context_sha256": hashlib.sha256(material).hexdigest(),
        "synthetic_media": bool(internal_manifest.get("synthetic_media")),
        "disclosure": (
            str(internal_manifest.get("disclosure") or "")[:500]
            if internal_manifest.get("synthetic_media")
            else ""
        ),
    }


def _manifest_definition(
    settings: Settings,
    internal_manifest: dict,
    provenance_id: str,
) -> dict:
    definition = {
        "alg": settings.c2pa_signing_algorithm,
        "claim_generator": "Identity Media Studio",
        "claim_generator_info": [
            {
                "name": "Identity Media Studio",
                "version": "4",
            }
        ],
        "assertions": [
            {
                "label": "org.identitymediastudio.provenance",
                "data": _public_claim(internal_manifest, provenance_id),
            }
        ],
    }
    if not settings.c2pa_signer_path:
        definition["private_key"] = str(settings.c2pa_signing_key)
        definition["sign_cert"] = str(settings.c2pa_signing_certificate)
    if settings.c2pa_tsa_url:
        definition["ta_url"] = settings.c2pa_tsa_url
    return definition


def _validation_errors(report: dict, *, enforce_trust: bool) -> list[dict]:
    statuses = report.get("validation_status") or report.get("validationStatus") or []
    if not isinstance(statuses, list):
        return [{"code": "validation_status.invalid", "explanation": "not a list"}]
    failures = []
    for status in statuses:
        if not isinstance(status, dict):
            failures.append({"code": "validation_status.invalid"})
            continue
        code = str(status.get("code") or status.get("status") or "")
        markers = ["invalid", "mismatch", "missing", "malformed", "error"]
        if enforce_trust:
            markers.append("untrusted")
        if any(marker in code.casefold() for marker in markers):
            failures.append(status)
    return failures


async def embed_and_verify(
    source: Path,
    *,
    internal_manifest: dict,
    settings: Settings,
    work_dir: Path,
) -> ContentCredentialResult:
    """Return source unchanged when disabled; otherwise return a validated signed copy."""
    if settings.c2pa_mode == "disabled":
        return ContentCredentialResult(path=source, metadata=None)
    if settings.c2pa_mode != "c2patool":
        raise ContentCredentialError(f"unsupported C2PA mode {settings.c2pa_mode!r}")
    if not source.is_file() or source.stat().st_size == 0:
        raise ContentCredentialError("C2PA source output is missing or empty")
    work_dir.mkdir(parents=True, exist_ok=True)
    provenance_id = str(uuid.uuid4())
    definition_path = work_dir / f"{source.stem}.c2pa-manifest.json"
    signed_path = work_dir / f"{source.stem}.content-credential{source.suffix}"
    definition_path.write_text(
        json.dumps(
            _manifest_definition(settings, internal_manifest, provenance_id),
            sort_keys=True,
            separators=(",", ":"),
        ),
        encoding="utf-8",
    )
    arguments = [
        str(source),
        "--manifest",
        str(definition_path),
        "--output",
        str(signed_path),
        "--force",
    ]
    if settings.c2pa_signer_path:
        arguments.extend(["--signer-path", settings.c2pa_signer_path])
    await _run_tool(settings, arguments)
    if not signed_path.is_file() or signed_path.stat().st_size == 0:
        raise ContentCredentialError("c2patool did not create a signed output")

    try:
        metadata = await verify_file(signed_path, settings=settings)
    except ContentCredentialError:
        signed_path.unlink(missing_ok=True)
        raise
    return ContentCredentialResult(
        path=signed_path, metadata={**metadata, "provenance_id": provenance_id}
    )


async def verify_file(path: Path, *, settings: Settings) -> dict:
    """Cryptographically validate an embedded credential and optional configured trust."""
    if not path.is_file() or path.stat().st_size == 0:
        raise ContentCredentialError("C2PA verification target is missing or empty")
    validation_args = [str(path)]
    if settings.c2pa_trust_anchors:
        validation_args.extend(
            [
                "trust",
                "--trust_anchors",
                str(settings.c2pa_trust_anchors),
            ]
        )
    raw_report = await _run_tool(settings, validation_args)
    try:
        report = json.loads(raw_report)
    except json.JSONDecodeError:
        raise ContentCredentialError("c2patool returned a non-JSON validation report") from None
    errors = _validation_errors(
        report,
        enforce_trust=bool(settings.c2pa_trust_anchors),
    )
    if errors:
        raise ContentCredentialError(
            "C2PA validation failed: "
            + "; ".join(str(item.get("code") or item) for item in errors[:10])
        )
    active_manifest = report.get("active_manifest") or report.get("activeManifest")
    if not active_manifest:
        raise ContentCredentialError("C2PA validation report has no active manifest")
    final_sha256 = hashlib.sha256(path.read_bytes()).hexdigest()
    return {
        "schema": "identity-media-studio.c2pa-result.v1",
        "specification": "C2PA 2.4",
        "active_manifest": str(active_manifest),
        "output_sha256": final_sha256,
        "validated": True,
        "trust_anchors_configured": bool(settings.c2pa_trust_anchors),
        "validation_status": report.get("validation_status", []),
    }


def c2patool_available(settings: Settings) -> bool:
    return settings.c2pa_mode == "c2patool" and shutil.which(settings.c2patool_path) is not None
