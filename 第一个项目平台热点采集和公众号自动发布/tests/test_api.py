import unittest
import uuid

from fastapi.testclient import TestClient
from sqlalchemy import delete, select

from hotpress.api import _expand_pipeline_steps, app, engine
from hotpress.models import article, hot_topic


class AuthApiTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.client = TestClient(app)

    def test_health(self):
        response = self.client.get("/health")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["status"], "ok")

    def test_login_wrong_password(self):
        response = self.client.post("/auth/login", json={"username": "admin", "password": "wrong"})
        self.assertEqual(response.status_code, 401)

    def test_login_and_protected_endpoint(self):
        response = self.client.post("/auth/login", json={"username": "admin", "password": "admin123"})
        self.assertEqual(response.status_code, 200)
        token = response.json()["token"]
        headers = {"Authorization": f"Bearer {token}"}
        self.assertEqual(self.client.get("/dashboard/summary", headers=headers).status_code, 200)

    def test_protected_endpoint_requires_token(self):
        response = self.client.get("/dashboard/summary")
        self.assertEqual(response.status_code, 401)

    def test_daily_index_and_date_filters(self):
        login = self.client.post(
            "/auth/login",
            json={"username": "admin", "password": "admin123"},
        )
        headers = {"Authorization": f"Bearer {login.json()['token']}"}

        index = self.client.get("/activity/dates", headers=headers)
        self.assertEqual(index.status_code, 200)
        if not index.json()["items"]:
            self.skipTest("no activity data available")

        latest = index.json()["items"][0]
        materials = self.client.get(
            "/materials",
            params={"date": latest["date"], "page": 1, "size": 5},
            headers=headers,
        )
        articles = self.client.get(
            "/articles",
            params={"date": latest["date"], "page": 1, "size": 5},
            headers=headers,
        )

        self.assertEqual(materials.status_code, 200)
        self.assertEqual(articles.status_code, 200)
        self.assertEqual(materials.json()["total"], latest["material_count"])
        self.assertEqual(articles.json()["total"], latest["article_count"])
        if materials.json()["items"]:
            self.assertEqual(materials.json()["items"][0]["daily_id"], 1)
            collected_times = [
                item["collected_at"] for item in materials.json()["items"]
            ]
            self.assertEqual(collected_times, sorted(collected_times, reverse=True))
        if articles.json()["items"]:
            self.assertEqual(
                articles.json()["items"][0]["daily_id"],
                1,
            )

    def test_topic_feedback_updates_status(self):
        title = f"api-topic-{uuid.uuid4().hex}"
        with engine.begin() as conn:
            conn.execute(hot_topic.insert().values(
                title=title,
                source_item_ids=[],
                status="candidate",
            ))

        try:
            login = self.client.post(
                "/auth/login",
                json={"username": "admin", "password": "admin123"},
            )
            headers = {"Authorization": f"Bearer {login.json()['token']}"}
            with engine.connect() as conn:
                topic_id = conn.execute(
                    select(hot_topic.c.id).where(hot_topic.c.title == title)
                ).scalar_one()

            all_topics = self.client.get("/topics", headers=headers)
            self.assertEqual(all_topics.status_code, 200)
            self.assertTrue(any(item["id"] == topic_id for item in all_topics.json()["items"]))

            collected = self.client.post(
                f"/topics/{topic_id}/feedback",
                json={"feedback": "collect"},
                headers=headers,
            )
            self.assertEqual(collected.status_code, 200)
            self.assertEqual(collected.json()["status"], "selected")

            reset_collected = self.client.post(
                f"/topics/{topic_id}/feedback",
                json={"feedback": "reset"},
                headers=headers,
            )
            self.assertEqual(reset_collected.status_code, 200)
            self.assertEqual(reset_collected.json()["status"], "candidate")

            rejected = self.client.post(
                f"/topics/{topic_id}/feedback",
                json={"feedback": "dislike"},
                headers=headers,
            )
            self.assertEqual(rejected.status_code, 200)
            self.assertEqual(rejected.json()["status"], "rejected")

            reset_rejected = self.client.post(
                f"/topics/{topic_id}/feedback",
                json={"feedback": "reset"},
                headers=headers,
            )
            self.assertEqual(reset_rejected.status_code, 200)
            self.assertEqual(reset_rejected.json()["status"], "candidate")
        finally:
            with engine.begin() as conn:
                conn.execute(delete(hot_topic).where(hot_topic.c.title == title))

    def test_generated_topic_returns_article_id(self):
        title = f"api-generated-topic-{uuid.uuid4().hex}"
        with engine.begin() as conn:
            topic_id = conn.execute(
                hot_topic.insert().values(
                    title=title,
                    source_item_ids=[],
                    status="generated",
                )
            ).inserted_primary_key[0]
            article_id = conn.execute(
                article.insert().values(
                    hot_topic_id=topic_id,
                    title=[title],
                    content_md="正文",
                    content_html="<p>正文</p>",
                    gate_status="passed",
                )
            ).inserted_primary_key[0]

        try:
            login = self.client.post(
                "/auth/login",
                json={"username": "admin", "password": "admin123"},
            )
            headers = {"Authorization": f"Bearer {login.json()['token']}"}
            response = self.client.get(
                "/topics",
                params={"status": "generated", "size": 100},
                headers=headers,
            )
            self.assertEqual(response.status_code, 200)
            item = next(item for item in response.json()["items"] if item["id"] == topic_id)
            self.assertEqual(item["article_id"], article_id)

            with engine.begin() as conn:
                conn.execute(delete(article).where(article.c.id == article_id))

            refreshed = self.client.get(
                "/topics",
                params={"status": "generated", "size": 100},
                headers=headers,
            )
            self.assertEqual(refreshed.status_code, 200)
            self.assertFalse(any(item["id"] == topic_id for item in refreshed.json()["items"]))

            all_topics = self.client.get(
                "/topics",
                params={"size": 100},
                headers=headers,
            )
            refreshed_topic = next(item for item in all_topics.json()["items"] if item["id"] == topic_id)
            self.assertEqual(refreshed_topic["status"], "candidate")
        finally:
            with engine.begin() as conn:
                conn.execute(delete(article).where(article.c.hot_topic_id == topic_id))
                conn.execute(delete(hot_topic).where(hot_topic.c.id == topic_id))

    def test_delete_topic_endpoint(self):
        title = f"api-delete-topic-{uuid.uuid4().hex}"
        with engine.begin() as conn:
            topic_id = conn.execute(
                hot_topic.insert().values(
                    title=title,
                    source_item_ids=[],
                    status="candidate",
                )
            ).inserted_primary_key[0]

        try:
            login = self.client.post(
                "/auth/login",
                json={"username": "admin", "password": "admin123"},
            )
            headers = {"Authorization": f"Bearer {login.json()['token']}"}
            response = self.client.delete(f"/topics/{topic_id}", headers=headers)
            self.assertEqual(response.status_code, 200)
            self.assertEqual(response.json()["deleted"], 1)

            gone = self.client.delete(f"/topics/{topic_id}", headers=headers)
            self.assertEqual(gone.status_code, 404)
        finally:
            with engine.begin() as conn:
                conn.execute(delete(hot_topic).where(hot_topic.c.id == topic_id))

    def test_validation_error_is_user_friendly(self):
        login = self.client.post(
            "/auth/login",
            json={"username": "admin", "password": "admin123"},
        )
        headers = {"Authorization": f"Bearer {login.json()['token']}"}
        response = self.client.get("/materials", params={"page": 0}, headers=headers)
        self.assertEqual(response.status_code, 422)
        self.assertEqual(response.json()["detail"], "页码超出允许范围，请重新填写。")

    def test_pipeline_run_in_accepts_regenerate_fields(self):
        from hotpress.schemas import PipelineRunIn

        body = PipelineRunIn(allow_regenerate=True, max_regenerate_rounds=3)
        self.assertTrue(body.allow_regenerate)
        self.assertEqual(body.max_regenerate_rounds, 3)

        default = PipelineRunIn()
        self.assertFalse(default.allow_regenerate)
        self.assertEqual(default.max_regenerate_rounds, 2)
    def test_pipeline_steps_ignore_client_selection_order(self):
        steps = _expand_pipeline_steps(["content", "collect", "analysis"])
        self.assertEqual(
            steps,
            ["collect", "analysis", "generate", "gate", "publish"],
        )


class PipelinePlatformStateApiTest(unittest.TestCase):
    """采集平台失败状态查询与人工恢复接口。"""

    @classmethod
    def setUpClass(cls):
        cls.client = TestClient(app)
        login = cls.client.post(
            "/auth/login", json={"username": "admin", "password": "admin123"}
        )
        cls.headers = {"Authorization": f"Bearer {login.json()['token']}"}

    def test_platform_states_require_token(self):
        self.assertEqual(self.client.get("/pipeline/platforms").status_code, 401)

    def test_platform_states_list_known_platforms(self):
        response = self.client.get("/pipeline/platforms", headers=self.headers)
        self.assertEqual(response.status_code, 200)
        platforms = {item["platform"] for item in response.json()["items"]}
        self.assertEqual(platforms, {"github", "v2ex", "bilibili", "zhihu"})

    def test_resume_resets_platform_failure_state(self):
        response = self.client.post(
            "/pipeline/platforms/github/resume", headers=self.headers
        )
        self.assertEqual(response.status_code, 200)
        self.assertFalse(response.json()["paused"])
        self.assertEqual(response.json()["consecutive_failures"], 0)

    def test_resume_rejects_unknown_platform(self):
        response = self.client.post(
            "/pipeline/platforms/weibo/resume", headers=self.headers
        )
        self.assertEqual(response.status_code, 400)


if __name__ == "__main__":
    unittest.main()
