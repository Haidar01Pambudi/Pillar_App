"""reporting views
Revision ID: 0002
Revises: 0001
Create Date: 2026-11-26 13:48:06.451370
"""
from alembic import op
import sqlalchemy as sa


revision = '0002'
down_revision = '0001'
branch_labels = None
depends_on = None


def upgrade() -> None:
    # Open issues have no closed date; 0001 wrongly made the column NOT NULL
    # (contradicting ck_issue_closed_after_open and the application code).
    op.alter_column('issue', 'closed_date', existing_type=sa.Date(), nullable=True)

    op.execute("""
    CREATE VIEW v_system AS
    SELECT
        s.id AS system_id,
        s.serial_number,
        s.contract_name,
        s.brand_name,
        s.project_name,
        s.project_year,
        p.name  AS province,
        c.name  AS city,
        cu.value AS customer,
        s.customer_division,
        s.customer_detail,
        st.value AS system_type,
        ap.value AS antenna_position,
        sv.name  AS sw_version,
        sr.value AS server,
        s."interception_Module" AS interception_module,
        s.bts_count,
        ss.value AS system_status,
        ss.meta ->> 'stage' AS system_stage,
        COALESCE((ss.meta ->> 'final')::boolean, false) AS is_final,
        s.hardware_status,
        s.date_arrive_jakarta,
        s.material_check_date,
        s.inspection_start, s.inspection_end,
        s."SAT_start" AS sat_start, s."SAT_end" AS sat_end,
        s.training_start, s.training_end,
        s.regional_training_start, s.regional_training_end,
        s.delivery_date,
        s.contact_person,
        s.remarks,
        s.need_review,
        s.review_note,
        s.created_at,
        s.updated_at
    FROM system s
    LEFT JOIN province p         ON p.id  = s.province_id
    LEFT JOIN city c             ON c.id  = s.city_id
    LEFT JOIN lookup_item cu     ON cu.id = s.customer_id
    LEFT JOIN lookup_item st     ON st.id = s.system_type_id
    LEFT JOIN lookup_item ap     ON ap.id = s.antenna_position_id
    LEFT JOIN lookup_item sr     ON sr.id = s.server_id
    LEFT JOIN lookup_item ss     ON ss.id = s.status_id
    LEFT JOIN software_version sv ON sv.id = s.sw_version_id
    WHERE s.deleted_at IS NULL
    """)

    op.execute("""
    CREATE VIEW v_issue_metrics AS
    SELECT
        i.id AS issue_id,
        i.key AS issue_key,
        i.system_id,
        sy.serial_number,
        i.tittle AS title,
        i.issue_date,
        i.closed_date,
        st.value AS status,
        COALESCE((st.meta ->> 'closed')::boolean, false) AS is_closed,
        ca.value AS category,
        pr.value AS priority,
        u.full_name AS pic,
        sv.name AS sw_version,
        fv.name AS fixed_in_version,
        (COALESCE(i.closed_date, CURRENT_DATE) - i.issue_date) AS days_open,
        CASE
            WHEN COALESCE((st.meta ->> 'closed')::boolean, false) THEN NULL
            WHEN CURRENT_DATE - i.issue_date <= 7  THEN '0-7 days'
            WHEN CURRENT_DATE - i.issue_date <= 30 THEN '8-30 days'
            WHEN CURRENT_DATE - i.issue_date <= 90 THEN '31-90 days'
            ELSE '90+ days'
        END AS age_bucket
    FROM issue i
    JOIN system sy            ON sy.id = i.system_id
    LEFT JOIN lookup_item st  ON st.id = i.status_id
    LEFT JOIN lookup_item ca  ON ca.id = i.category_id
    LEFT JOIN lookup_item pr  ON pr.id = i.priority_id
    LEFT JOIN app_user u      ON u.id  = i.pic_id
    LEFT JOIN software_version sv ON sv.id = i.sw_version_id
    LEFT JOIN software_version fv ON fv.id = i.fixed_in_version_id
    WHERE i.deleted_at IS NULL
    """)


def downgrade() -> None:
    op.execute("DROP VIEW IF EXISTS v_issue_metrics")
    op.execute("DROP VIEW IF EXISTS v_system")
    op.alter_column('issue', 'closed_date', existing_type=sa.Date(), nullable=False)
