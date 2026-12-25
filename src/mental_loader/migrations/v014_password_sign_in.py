"""Add optional email and password credentials to existing accounts."""

from sqlalchemy import text


def upgrade(connection):
    connection.execute(text("ALTER TABLE users ADD COLUMN email VARCHAR(254)"))
    connection.execute(text("ALTER TABLE users ADD COLUMN password_hash VARCHAR(255)"))
    connection.execute(text("CREATE UNIQUE INDEX users_email ON users(email)"))
