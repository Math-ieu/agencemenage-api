import tempfile
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase, override_settings

from blog.models import Category, Post


class PublicBlogProxyHttpsTests(TestCase):
    def test_public_blog_uses_https_media_url_behind_tls_proxy(self):
        with tempfile.TemporaryDirectory() as media_dir:
            with override_settings(
                ALLOWED_HOSTS=["agencemenage-api.up.railway.app", "testserver"],
                MEDIA_ROOT=media_dir,
            ):
                cat = Category.objects.create(name="Conseils", slug="conseils")
                tiny_png = (
                    b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01"
                    b"\x00\x00\x00\x01\x08\x02\x00\x00\x00\x90wS\xde\x00\x00"
                    b"\x00\x0cIDATx\x9cc`\x00\x00\x00\x02\x00\x01H\xaf\xa4q"
                    b"\x00\x00\x00\x00IEND\xaeB`\x82"
                )
                post = Post.objects.create(
                    title="Article test HTTPS",
                    slug="article-test-https",
                    content="<p>Contenu de test</p>",
                    excerpt="Résumé",
                    category=cat,
                    status=Post.PUBLISHED,
                    featured_image=SimpleUploadedFile("cover.png", tiny_png, content_type="image/png"),
                )

                res = self.client.get(
                    f"/api/public/blog/posts/{post.slug}/",
                    HTTP_HOST="agencemenage-api.up.railway.app",
                    HTTP_X_FORWARDED_PROTO="https",
                )
                self.assertEqual(res.status_code, 200)
                featured = res.json().get("featured_image") or ""
                self.assertTrue(
                    featured.startswith("https://agencemenage-api.up.railway.app/"),
                    f"Expected https URL behind TLS proxy, got: {featured}",
                )

    def test_public_blog_list_exposes_related_services(self):
        cat = Category.objects.create(name="Conseils", slug="conseils-list")
        Post.objects.create(
            title="Article avec services",
            slug="article-avec-services",
            content="<p>Contenu</p>",
            excerpt="Extrait",
            category=cat,
            status=Post.PUBLISHED,
            related_services=[
                {"name": "Ménage standard", "url": "/services/particulier/menage-standard"},
                {"name": "Grand ménage", "url": "/services/particulier/grand-menage"},
            ],
        )

        res = self.client.get("/api/public/blog/posts/")
        self.assertEqual(res.status_code, 200)
        results = res.json().get("results", [])
        self.assertEqual(len(results), 1)
        self.assertEqual(
            results[0].get("related_services"),
            [
                {"name": "Ménage standard", "url": "/services/particulier/menage-standard"},
                {"name": "Grand ménage", "url": "/services/particulier/grand-menage"},
            ],
        )
