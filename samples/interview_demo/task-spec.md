# Interview demo task specification

## Goal

Implement a small **items** API in `workspace/` with:

1. **Pagination** on `list_items` (`limit` / `offset`, echo paging fields, preserve `total`).
2. **Input validation** on `create_item` (non-empty `name`, `qty >= 0`, clear `errorCode`).
3. **Tests** in `workspace/tests/test_items.py` must pass.

## Role split (two external products)

| Role | Owns | Must not silently rewrite |
| --- | --- | --- |
| Role A (product 1) | `items_api/app.py` list pagination + related tests | Role B validation rules |
| Role B (product 2) | `items_api/validation.py` (+ create path wiring if needed) | Role A pagination contract |

A human (or independent reviewer role) reviews once, records **reviewer identity**, and opens **one directed rework** if needed. Acceptance binds the same frozen candidate / integration version that was checked.

## Non-goals

- Full FastAPI/ASGI server (stdlib callables are enough).
- Host terminal / arbitrary PowerShell (use Runner profiles if checks must run).
- Claiming product session resume from `--resume` alone.
- Storing API keys, private chat logs, or raw credentials in evidence.

## Done when

- Offline verify script exits 0 on the candidate workspace.
- Platform path (when products available): stop evidence honest → freeze → check → review → optional rework → integrate → user accept on the same manifest.
- One failure scenario documented with readable platform outcome (see `failure-case.md`).
