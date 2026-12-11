# Documentation

Start with the [README](../README.md) for what Thought Pins is and how to run it locally.
This index is everything else.

Root-level files are the contracts consulted most often; the folders below hold supporting
material grouped so each surface stays easy to audit.

## Start here

| | |
| --- | --- |
| [How your data is handled](DATA_HANDLING.md) | Custody, what leaves the service and when, export, deletion, self-hosting, known gaps |
| [Long-term operation](operations/LONG_TERM_OPERATION.md) | Running v1.0 unattended: what stays fixed, what can change on its own, and the setting that fixes each |
| [ARCHITECTURE_MODULES.md](../ARCHITECTURE_MODULES.md) | Which module owns which concern. **Read before adding a feature.** |
| [Codebase walkthrough](architecture/TECHNICAL_REVIEW_GUIDE.md) | Module boundaries, local examples and verification commands |
| [RUNNING.md](operations/RUNNING.md) | Full local setup, the API surface, and pre-deploy checks |
| [TECHNICAL_SPEC.md](../TECHNICAL_SPEC.md) | Runtime, configuration, API and persistence contracts |
| [AGENTS.md](../AGENTS.md) | Conventions for AI coding agents working in this repo |

## Architecture

| | |
| --- | --- |
| [RETRIEVAL_ARCHITECTURE.md](architecture/RETRIEVAL_ARCHITECTURE.md) | Eight retrieval channels, score fusion, temporal metadata and evaluation scope |
| [MEMORY_ARCHITECTURE_REVIEW.md](architecture/MEMORY_ARCHITECTURE_REVIEW.md) | Memory design decisions, historical measurements and open questions |
| [ALTERNATIVES.md](architecture/ALTERNATIVES.md) | Related tools, overlapping workflows and comparison sources |
| [MEMORY_SALIENCE.md](architecture/MEMORY_SALIENCE.md) | How importance is estimated and bounded |
| [SOCIAL_EPISODIC_RELEVANCE.md](architecture/SOCIAL_EPISODIC_RELEVANCE.md) | Query-conditioned ranking over social and episodic detail |
| [EXTERNAL_MEMORY_BENCHMARKS.md](architecture/EXTERNAL_MEMORY_BENCHMARKS.md) | Dataset governance, calibration, holdout metrics, benchmark limits |
| [OBSIDIAN_INTEROPERABILITY.md](architecture/OBSIDIAN_INTEROPERABILITY.md) | The versioned vault export/import contract |
| [MOBILE_API_CONTRACT.md](architecture/MOBILE_API_CONTRACT.md) | The iOS/Android API contract |
| [APP_CORE_FOUNDATION.md](architecture/APP_CORE_FOUNDATION.md) | UI-free application primitives |
| [LOCAL_DEVICE_STORAGE.md](architecture/LOCAL_DEVICE_STORAGE.md) | On-device storage rules |
| [PLATFORM_CODEBASE_STRATEGY.md](architecture/PLATFORM_CODEBASE_STRATEGY.md) | Web, iOS, Android, and repository strategy |
| [TECHNICAL_DEBT_REGISTER.md](architecture/TECHNICAL_DEBT_REGISTER.md) | Known debt, tracked rather than forgotten |

## Research

| | |
| --- | --- |
| [September 2026 retrieval study](research/2026-09-retrieval/README.md) | Results, negative controls, cost and no-paid-call reproduction |
| [Study protocol](research/2026-09-retrieval/PROTOCOL.md) | Data exposure, frozen comparisons and statistical decision rules |
| [Benchmark accuracy audit](research/2026-09-retrieval/AUDIT.md) | Independent arithmetic, raw-data checks, per-question changes and precise claim boundaries |
| [Public artifact contract](research/2026-09-retrieval/ARTIFACTS.md) | Numeric features, fitted weights, predictions and dataset licenses |

## Operations

| | |
| --- | --- |
| [RUNNING.md](operations/RUNNING.md) | Local development through production configuration |
| [PRODUCTION_RUNBOOK.md](operations/PRODUCTION_RUNBOOK.md) | Deploy, rollback, backup, restore, launch checks |
| [PRODUCTION_PLAN.md](operations/PRODUCTION_PLAN.md) | Implementation sequence and launch dependencies |
| [PRODUCTION_DECISION.md](operations/PRODUCTION_DECISION.md) | Hosting and infrastructure decisions, with reasoning |
| [BACKEND_RELEASE_CHECKLIST.md](operations/BACKEND_RELEASE_CHECKLIST.md) | The backend release gate |
| [WEB_APP_RELEASE_CHECKLIST.md](operations/WEB_APP_RELEASE_CHECKLIST.md) | The backend-served web app gate |
| [SHARED_UPLOAD_STORAGE.md](operations/SHARED_UPLOAD_STORAGE.md) | Original-file ownership, encrypted resumable imports, migration and extraction checks |

## Product

| | |
| --- | --- |
| [PRODUCT.md](product/PRODUCT.md) | What the product does and why |
| [PERSONALITY_SPEC.md](product/PERSONALITY_SPEC.md) | Response personality contracts |
| [PRICING_PLAN.md](PRICING_PLAN.md) | Cost model and free-tier reasoning |
| [DESIGN.md](../DESIGN.md) · [DESIGN_SYSTEM.md](../DESIGN_SYSTEM.md) | Product design direction and the type/colour/motion system |

## Release

| | |
| --- | --- |
| [OPEN_SOURCE_RELEASE_CHECKLIST.md](release/OPEN_SOURCE_RELEASE_CHECKLIST.md) | What must be true before the repository goes public |
| [FREE_LAUNCH_POLICY.md](release/FREE_LAUNCH_POLICY.md) | The machine-checked no-monetisation contract |
| [PRIVACY_AND_STORE_READINESS.md](release/PRIVACY_AND_STORE_READINESS.md) | App Store and Play Store privacy readiness |
| [V1_1_0_REVIEW_LOG.md](release/V1_1_0_REVIEW_LOG.md) | The final review: every fix, where it lives, and the test that covers it |
| [RELEASE_VERSIONING.md](release/RELEASE_VERSIONING.md) | Backend, web, iOS, and Android versioning |
| [HOMEPAGE_MOTION_REVIEW.md](release/HOMEPAGE_MOTION_REVIEW.md) | Homepage structure, static architecture diagram, motion lifecycle and native graphics review |
| [APP_STORE_APPROVAL_PLAN.md](release/APP_STORE_APPROVAL_PLAN.md) · [APP_REVIEW_RISK_REGISTER.md](release/APP_REVIEW_RISK_REGISTER.md) | Submission plan and review risks |
| [APPLE_REVIEW_ANSWERS.md](release/APPLE_REVIEW_ANSWERS.md) · [LEGAL_REVIEW_NOTES.md](release/LEGAL_REVIEW_NOTES.md) | Prepared reviewer answers and legal notes |
| [MACOS_XCODE_APP_STORE_RUNBOOK.md](release/MACOS_XCODE_APP_STORE_RUNBOOK.md) · [MAC_XCODE_V1_EXECUTION_CHECKLIST.md](release/MAC_XCODE_V1_EXECUTION_CHECKLIST.md) | The native release procedure |

## Elsewhere

Public legal text is maintained in [`site/`](../site/) and published at thoughtpins.com.
Store-console evidence lives in [`deploy/store/`](../deploy/store/). Founder-only runtime
material stays under [`founder/`](../founder/) and is excluded from public and native release
artifacts. Historical design handoffs are retained outside this repository.
