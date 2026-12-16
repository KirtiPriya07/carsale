"""Tests never export to external services, whatever the developer's .env enables."""

import os

os.environ["LANGFUSE_ENABLED"] = "false"
