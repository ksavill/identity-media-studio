"""Supported least-privilege command line client for the Studio REST API."""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import sys
import uuid
from dataclasses import dataclass
from typing import Any

import httpx


@dataclass(frozen=True)
class RequestSpec:
    method: str
    path: str
    params: dict[str, Any] | None = None
    body: dict[str, Any] | None = None
    idempotency_key: str | None = None


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="studio-cli",
        description="Operate Identity Media Studio through its versioned REST API.",
    )
    parser.add_argument(
        "--url",
        default=os.getenv("STUDIO_URL", "http://localhost:8100"),
        help="Studio origin (default: STUDIO_URL or http://localhost:8100)",
    )
    parser.add_argument(
        "--token",
        default=os.getenv("STUDIO_API_TOKEN"),
        help="API token (prefer STUDIO_API_TOKEN)",
    )
    parser.add_argument(
        "--compact",
        action="store_true",
        help="Emit compact JSON",
    )
    commands = parser.add_subparsers(dest="command", required=True)

    projects = commands.add_parser("projects", help="List or create projects")
    project_commands = projects.add_subparsers(dest="operation", required=True)
    project_commands.add_parser("list")
    project_create = project_commands.add_parser("create")
    project_create.add_argument("--name", required=True)
    project_create.add_argument("--description", default="")
    project_create.add_argument("--idempotency-key")

    media = commands.add_parser("media", help="List project media")
    media_commands = media.add_subparsers(dest="operation", required=True)
    media_list = media_commands.add_parser("list")
    media_list.add_argument("--project-id", required=True, type=uuid.UUID)

    jobs = commands.add_parser("jobs", help="List or inspect jobs")
    job_commands = jobs.add_subparsers(dest="operation", required=True)
    job_commands.add_parser("list")
    job_show = job_commands.add_parser("show")
    job_show.add_argument("--job-id", required=True, type=uuid.UUID)

    identities = commands.add_parser("identities", help="List canonical identities")
    identity_commands = identities.add_subparsers(dest="operation", required=True)
    identity_list = identity_commands.add_parser("list")
    identity_list.add_argument("--query", default="")
    identity_list.add_argument("--limit", type=int, default=100, choices=range(1, 501))

    process = commands.add_parser("process", help="Start an idempotent media process job")
    process.add_argument("--media-id", required=True, type=uuid.UUID)
    process.add_argument("--preset", default="run_pipeline")
    process.add_argument("--idempotency-key")

    replacements = commands.add_parser(
        "face-replacements",
        help="List face-replacement requests",
    )
    replacement_commands = replacements.add_subparsers(
        dest="operation",
        required=True,
    )
    replacement_list = replacement_commands.add_parser("list")
    replacement_list.add_argument("--project-id", type=uuid.UUID)
    return parser


def _request_spec(args: argparse.Namespace) -> RequestSpec:
    if args.command == "projects" and args.operation == "list":
        return RequestSpec("GET", "projects")
    if args.command == "projects" and args.operation == "create":
        return RequestSpec(
            "POST",
            "projects",
            body={"name": args.name, "description": args.description},
            idempotency_key=args.idempotency_key or f"cli-project-{uuid.uuid4()}",
        )
    if args.command == "media" and args.operation == "list":
        return RequestSpec("GET", f"projects/{args.project_id}/media")
    if args.command == "jobs" and args.operation == "list":
        return RequestSpec("GET", "jobs")
    if args.command == "jobs" and args.operation == "show":
        return RequestSpec("GET", f"jobs/{args.job_id}")
    if args.command == "identities" and args.operation == "list":
        params = {"limit": args.limit}
        if args.query:
            params["q"] = args.query
        return RequestSpec("GET", "identities", params=params)
    if args.command == "process":
        return RequestSpec(
            "POST",
            f"media/{args.media_id}/process",
            body={"preset": args.preset, "params": {}},
            idempotency_key=args.idempotency_key or f"cli-process-{uuid.uuid4()}",
        )
    if args.command == "face-replacements" and args.operation == "list":
        params = {"project_id": str(args.project_id)} if args.project_id is not None else None
        return RequestSpec("GET", "face-replacements", params=params)
    raise ValueError("unsupported command")


async def execute(
    args: argparse.Namespace,
    *,
    transport: httpx.AsyncBaseTransport | None = None,
) -> Any:
    if not args.token:
        raise ValueError("an API token is required via --token or STUDIO_API_TOKEN")
    spec = _request_spec(args)
    headers = {
        "Authorization": f"Bearer {args.token}",
        "Accept": "application/json",
    }
    if spec.idempotency_key:
        headers["Idempotency-Key"] = spec.idempotency_key
    base_url = args.url.rstrip("/") + "/api/v1/"
    async with httpx.AsyncClient(
        base_url=base_url,
        headers=headers,
        transport=transport,
        timeout=60,
    ) as client:
        response = await client.request(
            spec.method,
            spec.path,
            params=spec.params,
            json=spec.body,
        )
    try:
        payload = response.json() if response.content else None
    except ValueError:
        payload = {"detail": response.text[:2000]}
    if response.is_error:
        detail = payload.get("detail") if isinstance(payload, dict) else payload
        raise RuntimeError(f"Studio returned {response.status_code}: {detail}")
    return payload


def main() -> None:
    parser = _parser()
    args = parser.parse_args()
    try:
        payload = asyncio.run(execute(args))
    except (httpx.HTTPError, RuntimeError, ValueError) as exc:
        parser.exit(1, f"studio-cli: {exc}\n")
    json.dump(
        payload,
        sys.stdout,
        indent=None if args.compact else 2,
        sort_keys=True,
    )
    sys.stdout.write("\n")


if __name__ == "__main__":
    main()
