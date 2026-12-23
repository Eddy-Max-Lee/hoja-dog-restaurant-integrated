"""PostgresPlaceRepository against a fake DB-API connection, plus the
consent page rendering (no raw subject, Chinese scope labels)."""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import httpx
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from starlette.applications import Starlette

from hoja_auth import AuthConfig, HojaAuthorization, SQLiteStore, oauth_routes
from hoja_mcp import InMemoryPlaceRepository
from place_repository import (ACCESS_PREDICATE, PostgresPlaceRepository,
                              line_user_id_from_subject)

ISSUER = "https://twtools.xyz"


class FakeCursor:
    def __init__(self, db):
        self.db, self.description, self._rows = db, [], []

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def execute(self, sql, params=()):
        self.db.queries.append((sql, params))
        self.description, self._rows = self.db.respond(sql, params)

    def fetchall(self):
        return self._rows


class FakeConn:
    """Minimal diary DB: two notebooks for U1 (own + member), one for U2."""

    NOTEBOOKS = [
        {"notebook_id": "nb1", "notebook_name": "我的收藏", "notebook_type": "personal",
         "owner_user_id": "U1", "source_table_name": "U1", "storage_version": 1},
        {"notebook_id": "nb2", "notebook_name": "美食街", "notebook_type": "group",
         "owner_user_id": "U9", "source_table_name": "g_food", "storage_version": 1},
        {"notebook_id": "nb3", "notebook_name": "別人的", "notebook_type": "personal",
         "owner_user_id": "U2", "source_table_name": "U2", "storage_version": 1},
    ]
    # ("nb3", "U1") is a stray member row on someone else's personal notebook.
    MEMBERS = {("nb2", "U1"), ("nb3", "U1")}
    TABLES = {
        "U1": [{"id": 1, "shop_name": "阿婆拉麵", "address": "台北市中正區",
                "conclusion": "湯頭好", "recomm_dish": "醬油拉麵", "contact": "",
                "latitude": "25.0", "longtitude": "121.5", "post_url": "",
                "gmap_link": ""},
               {"id": 2, "shop_name": "山海咖啡", "address": "台南市",
                "conclusion": "", "recomm_dish": "", "contact": "",
                "latitude": "", "longtitude": "", "post_url": "", "gmap_link": ""}],
        "g_food": [{"id": 3, "shop_name": "群組拉麵", "address": "新北市",
                    "conclusion": "", "recomm_dish": "", "contact": "",
                    "latitude": "", "longtitude": "", "post_url": "",
                    "gmap_link": ""}],
        "U2": [{"id": 4, "shop_name": "別人拉麵", "address": "高雄市",
                "conclusion": "", "recomm_dish": "", "contact": "",
                "latitude": "", "longtitude": "", "post_url": "", "gmap_link": ""}],
    }

    def __init__(self):
        self.queries = []

    def cursor(self):
        return FakeCursor(self)

    def rollback(self):
        pass

    def close(self):
        pass

    def respond(self, sql, params):
        if "FROM hoja_notebooks" in sql:
            assert ACCESS_PREDICATE in sql
            uid = params["user_id"]
            rows = [dict(nb) for nb in self.NOTEBOOKS
                    if (nb["notebook_type"] == "personal" and nb["owner_user_id"] == uid)
                    or (nb["notebook_type"] == "group"
                        and (nb["notebook_id"], uid) in self.MEMBERS)]
            return [(k,) for k in self.NOTEBOOKS[0]], rows
        if "information_schema.columns" in sql:
            cols = list(self.TABLES[params[0]][0].keys())
            return [("column_name",)], [{"column_name": c} for c in cols]
        for table, rows in self.TABLES.items():
            if f'FROM "{table}"' in sql:
                hits = rows
                if params and isinstance(params[0], str) and params[0].startswith("%"):
                    q = params[0].strip("%")
                    hits = [r for r in rows if q in r["shop_name"] or q in r["address"]]
                return [(k,) for k in rows[0]], [dict(r) for r in hits[: params[-1]]]
        raise AssertionError(sql)


def repo():
    return PostgresPlaceRepository(lambda: FakeConn(), cutover_ready=False)


class PlaceRepositoryTests(unittest.TestCase):
    def test_subject_parsing(self):
        self.assertEqual(line_user_id_from_subject("hoja:user:Uabc"), "Uabc")
        self.assertIsNone(line_user_id_from_subject("hoja:group:x"))
        self.assertEqual(repo().search("nonsense", "拉麵", 10), [])

    def test_only_accessible_notebooks(self):
        names = [p["name"] for p in repo().search("hoja:user:U1", "拉麵", 10)]
        self.assertEqual(names, ["阿婆拉麵", "群組拉麵"])  # not 別人拉麵

    def test_keyword_and_limit(self):
        self.assertEqual([p["name"] for p in repo().search("hoja:user:U1", "咖啡", 10)],
                         ["山海咖啡"])
        self.assertEqual(len(repo().search("hoja:user:U1", "", 1)), 1)
        self.assertEqual(len(repo().search("hoja:user:U1", "", 500)), 3)

    def test_access_rule_matches_web(self):
        source = (Path(__file__).resolve().parents[3] /
                  "bot/src/notebook_access.py").read_text()
        self.assertIn(ACCESS_PREDICATE, source)

    def test_offset_pages_through_everything(self):
        names = [p["name"] for i in range(4)
                 for p in repo().search("hoja:user:U1", "", 1, i)]
        self.assertEqual(names, ["阿婆拉麵", "山海咖啡", "群組拉麵"])

    def test_result_shape_and_source(self):
        hit = repo().search("hoja:user:U1", "阿婆", 5)[0]
        self.assertEqual((hit["diary"], hit["area"]), ("我的收藏", "台北市中正區"))
        self.assertEqual(repo().data_source, "postgres")
        self.assertEqual(InMemoryPlaceRepository().data_source, "mock")


class ConsentPageTests(unittest.IsolatedAsyncioTestCase):
    async def test_consent_page_hides_subject_and_labels_scopes(self):
        key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        pem = key.private_bytes(serialization.Encoding.PEM,
                                serialization.PrivateFormat.PKCS8,
                                serialization.NoEncryption())

        async def authenticator(request):
            return "hoja:user:Usecret123"

        config = AuthConfig(
            issuer=ISSUER, signing_key_pem=pem,
            resources={ISSUER + "/mcp": ["diary:read", "diary:write",
                                         "group:share", "custom:thing"]})
        provider = HojaAuthorization(config, SQLiteStore(), authenticator)
        provider.store.put_pending("req123", 9999999999, {
            "scopes": ["diary:read", "diary:write", "group:share", "custom:thing"],
            "redirect_uri": "https://claude.test/cb"})
        app = Starlette(routes=oauth_routes(provider))
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url=ISSUER,
                                     follow_redirects=False) as c:
            r = await c.get("/oauth/consent", params={"request": "req123"})
        self.assertEqual(r.status_code, 200)
        self.assertNotIn("Usecret123", r.text)
        self.assertNotIn("hoja:user:", r.text)
        for label in ("讀取你的食記", "新增與修改食記", "分享到 LINE 群組",
                      "custom:thing", "你的貪吃狗帳號", "授權連接", "拒絕"):
            self.assertIn(label, r.text)
        self.assertIn("prefers-color-scheme:dark", r.text)
        self.assertIn("style-src 'unsafe-inline'", r.headers["content-security-policy"])


if __name__ == "__main__":
    unittest.main()
