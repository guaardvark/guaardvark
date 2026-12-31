"""Cast: subject_samples.rendered_prompt, the prompt a finished sample was made with.

The add-column list in backend/app.py adds the column on boot; ``IF NOT
EXISTS`` keeps this revision safe where that ran.

Revision ID: v3_12_3_sample_rendered_prompt
Revises: v3_11_1_cast_cover_image
Create Date: 2026-12-31
"""
from alembic import op

revision = "v3_12_3_sample_rendered_prompt"
down_revision = "v3_11_1_cast_cover_image"
branch_labels = None
depends_on = None


def upgrade():
    op.execute("ALTER TABLE subject_samples ADD COLUMN IF NOT EXISTS rendered_prompt TEXT")


def downgrade():
    op.execute("ALTER TABLE subject_samples DROP COLUMN IF EXISTS rendered_prompt")
