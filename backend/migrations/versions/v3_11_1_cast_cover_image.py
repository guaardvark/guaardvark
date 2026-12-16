"""Cast: a member's chosen cover image, subjects.cover_image_path (#582).

The add-column list in backend/app.py adds the column on boot; ``IF NOT
EXISTS`` keeps this revision safe where that ran.

Revision ID: v3_11_1_cast_cover_image
Revises: v3_11_0_cast_planned_samples
Create Date: 2026-12-16
"""
from alembic import op

revision = "v3_11_1_cast_cover_image"
down_revision = "v3_11_0_cast_planned_samples"
branch_labels = None
depends_on = None


def upgrade():
    op.execute("ALTER TABLE subjects ADD COLUMN IF NOT EXISTS cover_image_path VARCHAR(1024)")


def downgrade():
    op.execute("ALTER TABLE subjects DROP COLUMN IF EXISTS cover_image_path")
