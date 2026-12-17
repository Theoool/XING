"""前端结构契约与显式演示模式的回归保护。"""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts" / "dev"))

from frontend_contract_lib import build_view, check_shape  # noqa: E402

_SPEC = {
    "components": {
        "schemas": {
            "Item": {
                "type": "object",
                "properties": {
                    "id": {"type": "string"},
                    "status": {"type": "string", "enum": ["ACTIVE", "PAUSED"]},
                    "note": {"anyOf": [{"type": "string"}, {"type": "null"}]},
                    "tags": {"type": "array", "items": {"type": "string"}},
                },
                "required": ["id", "status", "note"],
            }
        }
    }
}


def _view():
    return build_view(_SPEC, {"$ref": "#/components/schemas/Item"})


def test_matching_ts_shape_passes() -> None:
    shape = {
        "kind": "object",
        "props": {
            "id": {"optional": False, "type": {"kind": "string"}},
            "status": {
                "optional": False,
                "type": {
                    "kind": "union",
                    "members": [
                        {"kind": "literal", "value": "ACTIVE"},
                        {"kind": "literal", "value": "PAUSED"},
                    ],
                },
            },
            "note": {
                "optional": False,
                "type": {
                    "kind": "union",
                    "members": [{"kind": "null"}, {"kind": "string"}],
                },
            },
        },
    }
    assert check_shape(shape, _view(), request=False) == []


def test_enum_and_type_drift_are_rejected() -> None:
    shape = {
        "kind": "object",
        "props": {
            "id": {"optional": False, "type": {"kind": "number"}},
            "status": {
                "optional": False,
                "type": {"kind": "literal", "value": "DELETED"},
            },
            "note": {
                "optional": False,
                "type": {"kind": "union", "members": [{"kind": "null"}, {"kind": "string"}]},
            },
        },
    }
    errors = check_shape(shape, _view(), request=False)
    assert any("DELETED" in message for message in errors)
    assert any("number" in message for message in errors)


def test_request_must_cover_backend_required_fields() -> None:
    shape = {
        "kind": "object",
        "props": {
            "id": {"optional": False, "type": {"kind": "string"}},
        },
    }
    errors = check_shape(shape, _view(), request=True)
    assert any("status" in message and "必填" in message for message in errors)


def test_frontend_api_never_flips_global_demo_mode_on_request_error() -> None:
    api_dir = ROOT / "desktop" / "src" / "api"
    for file in api_dir.glob("*.ts"):
        text = file.read_text(encoding="utf-8")
        assert "dataMode.value = 'demo'" not in text, file
        assert "error.offline" not in text, file
    index = (api_dir / "index.ts").read_text(encoding="utf-8")
    assert "kind === 'match' ? 168 : 48" not in index
