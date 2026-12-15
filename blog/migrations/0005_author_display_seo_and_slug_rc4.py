# Generated for V6 RC4 — C17 (strip -preprod slug), C18 (A05 author_display_name), R-05 (A04 SEO meta fields)
from django.db import migrations, models


def clean_preprod_slugs(apps, schema_editor):
    Post = apps.get_model("blog", "Post")
    for post in Post.objects.filter(slug__endswith="-preprod"):
        target_slug = post.slug[: -len("-preprod")]
        if target_slug and not Post.objects.filter(slug=target_slug).exclude(pk=post.pk).exists():
            post.slug = target_slug
            post.save(update_fields=["slug"])


class Migration(migrations.Migration):

    dependencies = [
        ("blog", "0004_sync_rc3_blog_categories"),
    ]

    operations = [
        migrations.AddField(
            model_name="post",
            name="author_display_name",
            field=models.CharField(
                blank=True,
                default="",
                max_length=120,
                verbose_name="Signature auteur publique (défaut : Équipe Agence Ménage)",
            ),
        ),
        migrations.AddField(
            model_name="post",
            name="meta_title",
            field=models.CharField(
                blank=True,
                default="",
                max_length=160,
                verbose_name="Meta Title SEO",
            ),
        ),
        migrations.AddField(
            model_name="post",
            name="meta_description",
            field=models.CharField(
                blank=True,
                default="",
                max_length=320,
                verbose_name="Meta Description SEO",
            ),
        ),
        migrations.RunPython(clean_preprod_slugs, migrations.RunPython.noop),
    ]
