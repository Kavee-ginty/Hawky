import unittest
from unittest.mock import AsyncMock, patch

import httpx

from app.config import settings
from app.media_handler import media_handler


class GatewayCredentials(unittest.IsolatedAsyncioTestCase):
    async def test_media_key_only_sent_to_configured_gateway(self):
        with patch.object(settings, "WAHA_BASE_URL", "https://gateway.test:3000"), \
             patch.object(settings, "WAHA_API_KEY", "test-only"), \
             patch.object(httpx.AsyncClient, "get", new_callable=AsyncMock) as get:
            get.return_value = httpx.Response(200, content=b"file")
            for url, expected in [
                ("/file", True),
                ("https://gateway.test:3000/file", True),
                ("https://files.test/file", False),
                ("http://gateway.test:3000/file", False),
                ("https://gateway.test:3001/file", False),
            ]:
                with self.subTest(url=url):
                    await media_handler.download_media(url)
                    headers = get.call_args.kwargs["headers"]
                    self.assertEqual("X-Api-Key" in headers, expected)
