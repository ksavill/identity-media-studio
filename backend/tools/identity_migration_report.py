"""Report Phase 1 identity migration coverage without changing the database."""

import argparse
import asyncio
import json
from typing import Any

import sqlalchemy as sa

from studio.db.session import build_engine

REPORT_VERSION = "identity-migration-report/v1"


async def build_report() -> dict[str, Any]:
    engine = build_engine()
    try:
        async with engine.connect() as connection:
            version = (
                await connection.execute(sa.text("SELECT version_num FROM alembic_version"))
            ).scalar_one()
            counts = (
                await connection.execute(
                    sa.text(
                        """
                        SELECT
                          (SELECT count(*) FROM identities) AS identities,
                          (SELECT count(*) FROM global_speakers) AS global_speakers,
                          (SELECT count(*) FROM identity_observations) AS observations,
                          (SELECT count(*) FROM identity_match_assertions) AS assertions,
                          (SELECT count(*) FROM identity_references) AS reference_evidence,
                          (SELECT count(*) FROM identity_operations) AS reversible_operations,
                          (
                            SELECT count(*) FROM global_speakers
                            WHERE identity_id IS NULL
                          ) AS global_speakers_without_identity,
                          (
                            SELECT count(*) FROM speakers s
                            WHERE s.global_speaker_id IS NOT NULL
                              AND NOT EXISTS (
                                SELECT 1 FROM identity_observations io
                                WHERE io.source_entity_type = 'speaker'
                                  AND io.source_entity_id = s.id
                              )
                          ) AS linked_speakers_without_observation,
                          (
                            SELECT count(*) FROM voice_profiles
                            WHERE identity_id IS NULL
                          ) AS voice_profiles_without_identity,
                          (
                            SELECT count(*) FROM voice_profiles vp
                            WHERE vp.identity_id IS NOT NULL
                              AND NOT EXISTS (
                                SELECT 1 FROM identities i WHERE i.id = vp.identity_id
                              )
                          ) AS voice_profiles_with_missing_identity
                        """
                    )
                )
            ).mappings().one()
    finally:
        await engine.dispose()

    gaps = {
        key: int(counts[key])
        for key in (
            "global_speakers_without_identity",
            "linked_speakers_without_observation",
            "voice_profiles_without_identity",
            "voice_profiles_with_missing_identity",
        )
    }
    return {
        "report_version": REPORT_VERSION,
        "alembic_revision": version,
        "status": "ok" if not any(gaps.values()) else "gaps_detected",
        "counts": {
            key: int(counts[key])
            for key in (
                "identities",
                "global_speakers",
                "observations",
                "assertions",
                "reference_evidence",
                "reversible_operations",
            )
        },
        "gaps": gaps,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--fail-on-gaps",
        action="store_true",
        help="exit non-zero if any legacy record lacks canonical identity coverage",
    )
    args = parser.parse_args()
    report = asyncio.run(build_report())
    print(json.dumps(report, indent=2, sort_keys=True))
    if args.fail_on_gaps and report["status"] != "ok":
        raise SystemExit(2)


if __name__ == "__main__":
    main()
