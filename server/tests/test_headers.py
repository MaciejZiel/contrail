"""Security and cache headers, and the CSP shared with the nginx config."""

import pathlib
import tempfile
import unittest

from flightmap.app import CONTENT_SECURITY_POLICY, create_app
from flightmap.config import Settings

from .asgi import asgi_get


class HeadersTest(unittest.IsolatedAsyncioTestCase):
    async def test_static_pages_get_csp_and_sensible_cache_rules_and_api_gets_the_data_licence(self) -> None:
        with tempfile.TemporaryDirectory() as d:
            root = pathlib.Path(d)
            (root / "assets").mkdir()
            (root / "index.html").write_text("<html></html>")
            (root / "assets" / "app-abc123.js").write_text("1")
            (root / "maplibre").mkdir()
            (root / "maplibre" / "w.mjs").write_text("1")
            app = create_app(
                Settings(demo_mode=True, data_dir="", prefetch_regions="off", gzip=False, static_dir=d)
            )
            index = await asgi_get(app, "/")
            self.assertEqual(index.headers["cache-control"], "no-cache")
            self.assertEqual(index.headers["content-security-policy"], CONTENT_SECURITY_POLICY)
            self.assertEqual(index.headers["x-content-type-options"], "nosniff")
            asset = await asgi_get(app, "/assets/app-abc123.js")
            self.assertIn("immutable", asset.headers["cache-control"])
            api = await asgi_get(app, "/api/v1/health")
            self.assertIn("ODbL-1.0", api.headers["x-data-license"])
            self.assertNotIn("content-security-policy", api.headers)

    def test_the_nginx_snippet_sends_the_same_csp(self) -> None:
        conf = (
            pathlib.Path(__file__).resolve().parents[2] / "deploy" / "termux" / "nginx-headers.conf"
        ).read_text()
        self.assertIn(CONTENT_SECURITY_POLICY, conf)


if __name__ == "__main__":
    unittest.main()
