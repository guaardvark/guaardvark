"""Cast: planned shots approved without an image go back to planned (#530).

"Plan reference sheet" now stores its shots as status ``planned``; before, they
were ``pending`` and could be approved with no image. Those rows are put back to
planned and unapproved. backend/app.py runs the same statement on boot
(backend.models.CAST_PLANNED_SAMPLES_SQL); it is idempotent.

Revision ID: v3_11_0_cast_planned_samples
Revises: v3_7_0_night_shift
Create Date: 2026-12-10
"""
from alembic import op

revision = "v3_11_0_cast_planned_samples"
down_revision = "v3_7_0_night_shift"
branch_labels = None
depends_on = None

# Kept equal to backend.models.CAST_PLANNED_SAMPLES_SQL (checked by a test).
SQL = (
    "UPDATE subject_samples SET status = 'planned', approved = FALSE "
    "WHERE approved AND image_path IS NULL AND status IN ('pending', 'planned') "
    "AND NOT promoted_to_training"
)


def upgrade():
    op.execute(SQL)


def downgrade():
    # The approvals were on rows without an image; there is nothing to restore.
    pass
