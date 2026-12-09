"""lots and expiry dates

Revision ID: b6e1f04c2a17
Revises: a3c51e7b9d20
Create Date: 2026-12-09 10:00:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = 'b6e1f04c2a17'
down_revision: Union[str, Sequence[str], None] = 'a3c51e7b9d20'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema."""
    with op.batch_alter_table('products', schema=None) as batch_op:
        batch_op.add_column(sa.Column('track_expiry', sa.Boolean(), server_default=sa.false(), nullable=False))

    op.create_table('stock_lots',
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('location_id', sa.Integer(), nullable=False),
    sa.Column('product_id', sa.Integer(), nullable=False),
    sa.Column('lot_code', sa.String(length=40), nullable=False),
    sa.Column('expiry_date', sa.Date(), nullable=True),
    sa.Column('qty', sa.Integer(), nullable=False),
    sa.Column('received_at', sa.DateTime(), nullable=False),
    sa.ForeignKeyConstraint(['location_id'], ['locations.id'], ondelete='CASCADE'),
    sa.ForeignKeyConstraint(['product_id'], ['products.id'], ),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('location_id', 'product_id', 'lot_code')
    )
    with op.batch_alter_table('stock_lots', schema=None) as batch_op:
        batch_op.create_index(batch_op.f('ix_stock_lots_location_id'), ['location_id'], unique=False)
        batch_op.create_index(batch_op.f('ix_stock_lots_product_id'), ['product_id'], unique=False)
        batch_op.create_index(batch_op.f('ix_stock_lots_expiry_date'), ['expiry_date'], unique=False)

    with op.batch_alter_table('stock_movements', schema=None) as batch_op:
        batch_op.add_column(sa.Column('lot_id', sa.Integer(), nullable=True))
        batch_op.create_index(batch_op.f('ix_stock_movements_lot_id'), ['lot_id'], unique=False)
        batch_op.create_foreign_key('fk_stock_movements_lot_id', 'stock_lots', ['lot_id'], ['id'], ondelete='SET NULL')


def downgrade() -> None:
    """Downgrade schema."""
    with op.batch_alter_table('stock_movements', schema=None) as batch_op:
        batch_op.drop_constraint('fk_stock_movements_lot_id', type_='foreignkey')
        batch_op.drop_index(batch_op.f('ix_stock_movements_lot_id'))
        batch_op.drop_column('lot_id')

    with op.batch_alter_table('stock_lots', schema=None) as batch_op:
        batch_op.drop_index(batch_op.f('ix_stock_lots_expiry_date'))
        batch_op.drop_index(batch_op.f('ix_stock_lots_product_id'))
        batch_op.drop_index(batch_op.f('ix_stock_lots_location_id'))
    op.drop_table('stock_lots')

    with op.batch_alter_table('products', schema=None) as batch_op:
        batch_op.drop_column('track_expiry')
