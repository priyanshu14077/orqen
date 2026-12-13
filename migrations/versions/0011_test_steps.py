"""The steps of each test run: model calls, tool calls and an agent program's output.

One row per step, written by the grader in the same transaction as the test result.
The key includes the attempt, so a retried test keeps the steps of every try and a
redelivered result inserts nothing new.

`detail` holds what was sent and returned (a tool's input and result, a program's
stdout tail). On hidden tests that can reveal the hidden input, so it follows the rule
`test_results.output` already follows:

  contestants   every column of their own steps except `detail`; `detail` for sample
                tests through `judging.sample_test_steps`
  setters       `detail` for any submission to a problem they author, through
                `judging.authored_test_steps`
  admins        everything in the tenant
  workers       read and insert, scoped to the tenant

Writers must keep `detail` under its 16 KB cap (the grader truncates it): an
oversized row would fail the grader's whole transaction on every redelivery.

`self_reported` marks steps an agent program reported about itself. Its own code wrote
them, so they are shown but never trusted for scoring.

Revision ID: 0011
Revises: 0010
Create Date: 2026-12-13
"""

from alembic import op

revision = "0011"
down_revision = "0010"
branch_labels = None
depends_on = None

T = "tenant_id = (SELECT identity.tenant_id())"


def upgrade() -> None:
    op.execute("""
    CREATE TABLE judging.test_steps (
        submission_id  uuid NOT NULL,
        test_case_id   uuid NOT NULL,
        tenant_id      uuid NOT NULL,
        attempt        integer NOT NULL CHECK (attempt >= 1),
        seq            integer NOT NULL CHECK (seq >= 1),
        kind           text NOT NULL CHECK (kind IN ('model_call', 'tool_call', 'program')),
        tool_name      text CHECK (length(tool_name) BETWEEN 1 AND 64),
        ok             boolean NOT NULL,
        self_reported  boolean NOT NULL DEFAULT false,
        latency_ms     integer NOT NULL DEFAULT 0 CHECK (latency_ms >= 0),
        detail         jsonb NOT NULL DEFAULT '{}'
                           CHECK (octet_length(detail::text) <= 16384),
        created_at     timestamptz NOT NULL DEFAULT now(),
        PRIMARY KEY (submission_id, test_case_id, attempt, seq),
        CHECK ((kind = 'tool_call') = (tool_name IS NOT NULL)),
        FOREIGN KEY (tenant_id, submission_id)
            REFERENCES judging.submissions (tenant_id, id) ON DELETE CASCADE,
        FOREIGN KEY (tenant_id, test_case_id)
            REFERENCES authoring.test_cases (tenant_id, id)
    );
    """)

    # Both views run as their owner, which bypasses RLS, so each filters by the
    # session's tenant and user itself, as judging.sample_test_outputs does.
    op.execute("""
    CREATE VIEW judging.sample_test_steps WITH (security_barrier) AS
    SELECT st.submission_id, st.test_case_id, st.attempt, st.seq, st.kind, st.tool_name,
           st.ok, st.self_reported, st.latency_ms, st.detail
    FROM judging.test_steps st
    JOIN judging.submissions s ON s.id = st.submission_id
    JOIN authoring.test_cases t
      ON t.id = st.test_case_id AND t.problem_id = s.problem_id
    WHERE t.is_sample
      AND s.tenant_id = identity.tenant_id()
      AND s.user_id = identity.user_id();

    CREATE VIEW judging.authored_test_steps WITH (security_barrier) AS
    SELECT st.submission_id, st.test_case_id, st.attempt, st.seq, st.kind, st.tool_name,
           st.ok, st.self_reported, st.latency_ms, st.detail
    FROM judging.test_steps st
    JOIN judging.submissions s ON s.id = st.submission_id
    JOIN authoring.test_cases t
      ON t.id = st.test_case_id AND t.problem_id = s.problem_id
    WHERE s.tenant_id = identity.tenant_id()
      AND authoring.is_author(s.problem_id);

    GRANT SELECT ON judging.sample_test_steps TO orqen_contestant;
    GRANT SELECT ON judging.authored_test_steps TO orqen_setter;
    """)

    op.execute(f"""
    ALTER TABLE judging.test_steps ENABLE ROW LEVEL SECURITY;

    GRANT SELECT (submission_id, test_case_id, tenant_id, attempt, seq, kind, tool_name,
                  ok, self_reported, latency_ms, created_at)
        ON judging.test_steps TO orqen_contestant;
    GRANT SELECT ON judging.test_steps TO orqen_admin;
    GRANT SELECT, INSERT ON judging.test_steps TO orqen_worker;

    CREATE POLICY contestant_own ON judging.test_steps FOR SELECT TO orqen_contestant
        USING ({T} AND judging.owns_submission(submission_id));
    CREATE POLICY admin_tenant ON judging.test_steps FOR SELECT TO orqen_admin
        USING ({T});
    CREATE POLICY worker_tenant ON judging.test_steps TO orqen_worker USING ({T});
    """)


def downgrade() -> None:
    op.execute("""
    DROP VIEW judging.authored_test_steps;
    DROP VIEW judging.sample_test_steps;
    DROP TABLE judging.test_steps;
    """)
