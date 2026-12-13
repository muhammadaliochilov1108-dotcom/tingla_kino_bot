import os

os.environ.setdefault("BOT_TOKEN", "123456:TEST_BOT_TOKEN")
os.environ.setdefault("ADMIN_IDS", "111222333")
os.environ.setdefault("USE_WEBHOOK", "false")
os.environ.setdefault("WEBHOOK_SECRET", "test-secret-token-123")
os.environ.setdefault("DATABASE_URL", "sqlite+aiosqlite:///./test_tingla_music.db")
