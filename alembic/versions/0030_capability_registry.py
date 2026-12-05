"""S3.0: capability registry for versioned Skills and Tools.

The registry is intentionally read-only to the application role. Built-in
capabilities are seeded here; future user-defined skills get their own
workspace-scoped rows, but there is no public write API in S3.0.

Version rows are immutable by contract. The seed below contains only the
echo Skill and two deterministic Tools, enough to prove the runtime path
before any content-generation skill is introduced.
"""

from __future__ import annotations

import json
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0030_capability_registry"
down_revision: str | None = "0029_content_trash"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute(
        """
        CREATE TABLE skills (
            id              uuid PRIMARY KEY DEFAULT uuidv7(),
            workspace_id    uuid NULL REFERENCES workspaces(id) ON DELETE CASCADE,
            key             text NOT NULL,
            name            text NOT NULL,
            description     text NOT NULL DEFAULT '',
            status          text NOT NULL DEFAULT 'ACTIVE',
            current_version integer NOT NULL DEFAULT 1,
            created_at      timestamptz NOT NULL DEFAULT now(),
            updated_at      timestamptz NOT NULL DEFAULT now(),
            CONSTRAINT skills_status_check CHECK (status IN ('ACTIVE','ARCHIVED')),
            CONSTRAINT skills_current_version_check CHECK (current_version > 0)
        )
        """
    )
    op.execute(
        "CREATE UNIQUE INDEX uq_skills_global_key ON skills (key) "
        "WHERE workspace_id IS NULL"
    )
    op.execute(
        "CREATE UNIQUE INDEX uq_skills_workspace_key ON skills (workspace_id, key) "
        "WHERE workspace_id IS NOT NULL"
    )
    op.execute("CREATE INDEX idx_skills_status ON skills (status, key)")

    op.execute(
        """
        CREATE TABLE skill_versions (
            id              uuid PRIMARY KEY DEFAULT uuidv7(),
            skill_id        uuid NOT NULL REFERENCES skills(id) ON DELETE CASCADE,
            version         integer NOT NULL,
            definition      jsonb NOT NULL,
            input_schema    jsonb NOT NULL,
            output_schema   jsonb NOT NULL,
            prompt_fragments jsonb NOT NULL DEFAULT '{}'::jsonb,
            tool_allowlist  text[] NOT NULL DEFAULT '{}'::text[],
            model_policy    jsonb NOT NULL DEFAULT '{}'::jsonb,
            budget          jsonb NOT NULL DEFAULT '{}'::jsonb,
            created_by      uuid NULL REFERENCES users(id) ON DELETE SET NULL,
            created_at      timestamptz NOT NULL DEFAULT now(),
            CONSTRAINT skill_versions_version_check CHECK (version > 0),
            CONSTRAINT uq_skill_versions_skill_version UNIQUE (skill_id, version)
        )
        """
    )
    op.execute("CREATE INDEX idx_skill_versions_skill ON skill_versions (skill_id, version)")

    op.execute(
        """
        CREATE TABLE tools (
            id              uuid PRIMARY KEY DEFAULT uuidv7(),
            workspace_id    uuid NULL REFERENCES workspaces(id) ON DELETE CASCADE,
            key             text NOT NULL,
            name            text NOT NULL,
            description     text NOT NULL DEFAULT '',
            kind            text NOT NULL DEFAULT 'INTERNAL',
            side_effect     text NOT NULL DEFAULT 'READ',
            status          text NOT NULL DEFAULT 'ACTIVE',
            current_version integer NOT NULL DEFAULT 1,
            created_at      timestamptz NOT NULL DEFAULT now(),
            updated_at      timestamptz NOT NULL DEFAULT now(),
            CONSTRAINT tools_kind_check CHECK (kind IN ('INTERNAL','MCP','HTTP')),
            CONSTRAINT tools_side_effect_check CHECK (side_effect IN ('READ','WRITE','EXTERNAL')),
            CONSTRAINT tools_status_check CHECK (status IN ('ACTIVE','ARCHIVED')),
            CONSTRAINT tools_current_version_check CHECK (current_version > 0)
        )
        """
    )
    op.execute(
        "CREATE UNIQUE INDEX uq_tools_global_key ON tools (key) "
        "WHERE workspace_id IS NULL"
    )
    op.execute(
        "CREATE UNIQUE INDEX uq_tools_workspace_key ON tools (workspace_id, key) "
        "WHERE workspace_id IS NOT NULL"
    )
    op.execute("CREATE INDEX idx_tools_status ON tools (status, key)")

    op.execute(
        """
        CREATE TABLE tool_versions (
            id              uuid PRIMARY KEY DEFAULT uuidv7(),
            tool_id         uuid NOT NULL REFERENCES tools(id) ON DELETE CASCADE,
            version         integer NOT NULL,
            input_schema    jsonb NOT NULL,
            output_schema   jsonb NOT NULL,
            handler_key     text NOT NULL,
            timeout_ms      integer NOT NULL DEFAULT 10000,
            cost_policy     jsonb NOT NULL DEFAULT '{}'::jsonb,
            created_by      uuid NULL REFERENCES users(id) ON DELETE SET NULL,
            created_at      timestamptz NOT NULL DEFAULT now(),
            CONSTRAINT tool_versions_version_check CHECK (version > 0),
            CONSTRAINT tool_versions_timeout_check CHECK (timeout_ms > 0),
            CONSTRAINT uq_tool_versions_tool_version UNIQUE (tool_id, version)
        )
        """
    )
    op.execute("CREATE INDEX idx_tool_versions_tool ON tool_versions (tool_id, version)")

    # Registry is global built-in data plus future workspace rows. Application
    # users can read global rows; they cannot write any registry row in S3.0.
    op.execute("ALTER TABLE skills ENABLE ROW LEVEL SECURITY")
    op.execute(
        """
        CREATE POLICY skills_workspace_policy ON skills
        FOR SELECT
        USING (
            workspace_id IS NULL
            OR (
                workspace_id = app.current_workspace_id()
                AND app.is_workspace_member(workspace_id)
            )
        )
        """
    )
    op.execute("ALTER TABLE tools ENABLE ROW LEVEL SECURITY")
    op.execute(
        """
        CREATE POLICY tools_workspace_policy ON tools
        FOR SELECT
        USING (
            workspace_id IS NULL
            OR (
                workspace_id = app.current_workspace_id()
                AND app.is_workspace_member(workspace_id)
            )
        )
        """
    )
    op.execute("ALTER TABLE skill_versions ENABLE ROW LEVEL SECURITY")
    op.execute(
        """
        CREATE POLICY skill_versions_workspace_policy ON skill_versions
        FOR SELECT
        USING (
            EXISTS (
                SELECT 1 FROM skills s
                WHERE s.id = skill_versions.skill_id
                  AND (
                      s.workspace_id IS NULL
                      OR (
                          s.workspace_id = app.current_workspace_id()
                          AND app.is_workspace_member(s.workspace_id)
                      )
                  )
            )
        )
        """
    )
    op.execute("ALTER TABLE tool_versions ENABLE ROW LEVEL SECURITY")
    op.execute(
        """
        CREATE POLICY tool_versions_workspace_policy ON tool_versions
        FOR SELECT
        USING (
            EXISTS (
                SELECT 1 FROM tools t
                WHERE t.id = tool_versions.tool_id
                  AND (
                      t.workspace_id IS NULL
                      OR (
                          t.workspace_id = app.current_workspace_id()
                          AND app.is_workspace_member(t.workspace_id)
                      )
                  )
            )
        )
        """
    )

    op.execute(
        """
        DO $$
        BEGIN
            IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'xing_app') THEN
                GRANT SELECT ON skills, skill_versions, tools, tool_versions TO xing_app;
            END IF;
            IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'xing_worker') THEN
                GRANT SELECT ON skills, skill_versions, tools, tool_versions TO xing_worker;
            END IF;
        END
        $$;
        """
    )

    _seed_echo_and_tools(op.get_bind())


def _seed_echo_and_tools(bind: sa.Connection) -> None:
    skill_id = bind.execute(
        sa.text(
            """
            INSERT INTO skills (workspace_id, key, name, description, status, current_version)
            VALUES (NULL, 'skill.echo', 'Echo Skill',
                    'Capability runtime smoke test: echo input and count characters.',
                    'ACTIVE', 1)
            RETURNING id
            """
        )
    ).scalar_one()

    definition = {
        "key": "skill.echo",
        "version": 1,
        "steps": [{"type": "model", "purpose": "GENERATE"}],
        "guards": [],
        "stub_shape": {"echo": "str", "length": "int"},
        "routing": {
            "genre": "UTILITY",
            "channel": "GENERIC",
            "objective": "SMOKE_TEST",
            "evidence_policy": "NO_NEW_FACTS",
            "language": "zh",
            "input_shape": "SINGLE_ASSET",
            "risk": "LOW",
            "quality_profile": "STANDARD",
        },
    }
    input_schema = {
        "type": "object",
        "properties": {"text": {"type": "string", "minLength": 1}},
        "required": ["text"],
        "additionalProperties": False,
    }
    output_schema = {
        "type": "object",
        "properties": {
            "echo": {"type": "string"},
            "length": {"type": "integer"},
        },
        "required": ["echo", "length"],
        "additionalProperties": False,
    }
    prompt_fragments = {
        "generate": (
            "You are the XING capability smoke test. Repeat the input text exactly "
            "in `echo`; set `length` to the number of Unicode characters in that text. "
            "Return JSON only."
        )
    }
    model_policy = {"purpose": "GENERATE", "temperature": 0}
    budget = {"max_cost": "0.05", "max_steps": 2, "max_tokens": 2000}

    bind.execute(
        sa.text(
            """
            INSERT INTO skill_versions
                (skill_id, version, definition, input_schema, output_schema,
                 prompt_fragments, tool_allowlist, model_policy, budget)
            VALUES
                (:skill_id, 1, CAST(:definition AS jsonb), CAST(:input_schema AS jsonb),
                 CAST(:output_schema AS jsonb), CAST(:prompt_fragments AS jsonb),
                 '{}'::text[], CAST(:model_policy AS jsonb), CAST(:budget AS jsonb))
            """
        ),
        {
            "skill_id": skill_id,
            "definition": json.dumps(definition, ensure_ascii=False),
            "input_schema": json.dumps(input_schema, ensure_ascii=False),
            "output_schema": json.dumps(output_schema, ensure_ascii=False),
            "prompt_fragments": json.dumps(prompt_fragments, ensure_ascii=False),
            "model_policy": json.dumps(model_policy, ensure_ascii=False),
            "budget": json.dumps(budget, ensure_ascii=False),
        },
    )

    tools = [
        (
            "content.read",
            "Read Content",
            "Read one content row and its latest immutable version.",
            "xing.tools.content:read",
            {
                "type": "object",
                "properties": {"asset_id": {"type": "string"}},
                "required": ["asset_id"],
                "additionalProperties": False,
            },
            {
                "type": "object",
                "properties": {
                    "id": {"type": "string"},
                    "title": {"type": "string"},
                    "asset_type": {"type": "string"},
                    "version": {"type": "integer"},
                    "body": {"type": "string"},
                    "metadata": {"type": "object"},
                },
                "required": ["id", "title", "asset_type", "version", "body", "metadata"],
                "additionalProperties": False,
            },
        ),
        (
            "format.markdown",
            "Format Markdown",
            "Normalize model output into plain Markdown text.",
            "xing.tools.format:markdown",
            {
                "type": "object",
                "properties": {"text": {"type": "string"}},
                "required": ["text"],
                "additionalProperties": False,
            },
            {
                "type": "object",
                "properties": {"markdown": {"type": "string"}},
                "required": ["markdown"],
                "additionalProperties": False,
            },
        ),
    ]
    for key, name, description, handler_key, input_schema, output_schema in tools:
        tool_id = bind.execute(
            sa.text(
                """
                INSERT INTO tools
                    (workspace_id, key, name, description, kind, side_effect,
                     status, current_version)
                VALUES (NULL, :key, :name, :description, 'INTERNAL', 'READ', 'ACTIVE', 1)
                RETURNING id
                """
            ),
            {"key": key, "name": name, "description": description},
        ).scalar_one()
        bind.execute(
            sa.text(
                """
                INSERT INTO tool_versions
                    (tool_id, version, input_schema, output_schema, handler_key,
                     timeout_ms, cost_policy)
                VALUES
                    (:tool_id, 1, CAST(:input_schema AS jsonb),
                     CAST(:output_schema AS jsonb), :handler_key, 10000, '{}'::jsonb)
                """
            ),
            {
                "tool_id": tool_id,
                "input_schema": json.dumps(input_schema, ensure_ascii=False),
                "output_schema": json.dumps(output_schema, ensure_ascii=False),
                "handler_key": handler_key,
            },
        )


def downgrade() -> None:
    op.execute("DROP TABLE IF EXISTS tool_versions")
    op.execute("DROP TABLE IF EXISTS tools")
    op.execute("DROP TABLE IF EXISTS skill_versions")
    op.execute("DROP TABLE IF EXISTS skills")
