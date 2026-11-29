"""Remember a customer's Stripe linkage on the organization.

The hosted service's automated onboarding creates an organization when someone
subscribes through Stripe Checkout, and a later lifecycle webhook (payment
failed, subscription cancelled) has to find that organization again by its
Stripe customer id to suspend it. Two nullable columns carry that linkage; they
stay null for every self-hosted install and every org created by hand, so this
is inert unless Stripe is wired up. No card data is stored: Stripe holds it.
"""
from alembic import op
import sqlalchemy as sa


revision = "20261130_org_stripe_ids"
down_revision = "20261129_org_status"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "organizations",
        sa.Column("stripe_customer_id", sa.String(), nullable=True),
    )
    op.add_column(
        "organizations",
        sa.Column("stripe_subscription_id", sa.String(), nullable=True),
    )
    op.create_index(
        "ix_organizations_stripe_customer_id",
        "organizations",
        ["stripe_customer_id"],
    )


def downgrade() -> None:
    op.drop_index("ix_organizations_stripe_customer_id", table_name="organizations")
    op.drop_column("organizations", "stripe_subscription_id")
    op.drop_column("organizations", "stripe_customer_id")
