import re
from rest_framework import serializers
from django.contrib.auth import get_user_model
from agencemenage.validators import validate_uploaded_image
from .models import Category, Post, Tag, PostImage
from .sanitizer import sanitize_blog_html

User = get_user_model()
HEX_COLOR_RE = re.compile(r'^#[0-9A-Fa-f]{6}$')


class AuthorSerializer(serializers.ModelSerializer):
    class Meta:
        model = User
        fields = ["id", "first_name", "last_name", "full_name"]


class CategorySerializer(serializers.ModelSerializer):
    class Meta:
        model = Category
        fields = ["id", "name", "slug"]


class TagSerializer(serializers.ModelSerializer):
    class Meta:
        model = Tag
        fields = ["id", "name", "slug"]


class PostImageSerializer(serializers.ModelSerializer):
    class Meta:
        model = PostImage
        fields = ["id", "image", "alt", "caption", "order"]


DEFAULT_PUBLIC_AUTHOR = "Équipe Agence Ménage"


def resolve_public_author_name(post: Post) -> str:
    """C18 / A05 : 'Équipe Agence Ménage' par défaut, personnalisable depuis le back-office (jamais auteur technique)."""
    custom = (getattr(post, "author_display_name", "") or "").strip()
    if not custom or custom.lower().startswith("mathieu"):
        return DEFAULT_PUBLIC_AUTHOR
    return custom


class PostListSerializer(serializers.ModelSerializer):
    category_name = serializers.CharField(source="category.name", read_only=True)
    author_name = serializers.SerializerMethodField()
    tags = TagSerializer(many=True, read_only=True)

    class Meta:
        model = Post
        fields = [
            "id",
            "title",
            "slug",
            "excerpt",
            "category",
            "category_name",
            "status",
            "is_featured",
            "featured_image",
            "banner_color",
            "tags",
            "related_services",
            "author_display_name",
            "author_name",
            "meta_title",
            "meta_description",
            "published_at",
            "created_at",
        ]

    def get_author_name(self, obj):
        return resolve_public_author_name(obj)


class PublicPostDetailSerializer(serializers.ModelSerializer):
    """
    C18 / A05 : Serializer détail strictement public pour les articles de blog.
    N'expose jamais `author` ni `author_details` (aucune fuite de compte technique dans l'API ou le SSR).
    """
    category_details = CategorySerializer(source="category", read_only=True)
    author_name = serializers.SerializerMethodField()
    tags = TagSerializer(many=True, read_only=True)
    gallery = PostImageSerializer(many=True, read_only=True)

    class Meta:
        model = Post
        fields = [
            "id",
            "title",
            "slug",
            "excerpt",
            "content",
            "category",
            "category_details",
            "status",
            "is_featured",
            "featured_image",
            "banner_color",
            "tags",
            "gallery",
            "related_services",
            "author_display_name",
            "author_name",
            "meta_title",
            "meta_description",
            "published_at",
            "created_at",
            "updated_at",
        ]
        read_only_fields = fields

    def get_author_name(self, obj):
        return resolve_public_author_name(obj)

    def to_representation(self, instance):
        data = super().to_representation(instance)
        if data.get("content"):
            data["content"] = sanitize_blog_html(data["content"])
        # Éviter d'exposer un author_display_name technique éventuel
        if (data.get("author_display_name") or "").strip().lower().startswith("mathieu"):
            data["author_display_name"] = ""
        return data


class PostSerializer(serializers.ModelSerializer):
    category_details = CategorySerializer(source="category", read_only=True)
    author_details = AuthorSerializer(source="author", read_only=True)
    author_name = serializers.SerializerMethodField()
    tags = TagSerializer(many=True, read_only=True)
    gallery = PostImageSerializer(many=True, read_only=True)
    slug = serializers.SlugField(required=False, allow_blank=True, max_length=250)

    # Write-only fields for complex related data
    tag_names = serializers.ListField(
        child=serializers.CharField(max_length=50),
        write_only=True,
        required=False
    )

    class Meta:
        model = Post
        fields = "__all__"
        read_only_fields = ["author", "created_at", "updated_at"]

    def get_author_name(self, obj):
        return resolve_public_author_name(obj)

    def validate_content(self, value):
        return sanitize_blog_html(value)

    def validate_featured_image(self, value):
        if value:
            validate_uploaded_image(value)
        return value

    def validate_banner_color(self, value):
        if value and not HEX_COLOR_RE.match(value.strip()):
            raise serializers.ValidationError("La couleur de bannière doit être au format hexadécimal #RRGGBB.")
        return value

    def to_representation(self, instance):
        data = super().to_representation(instance)
        if data.get("content"):
            data["content"] = sanitize_blog_html(data["content"])
        return data

    def _validate_gallery_files(self, request):
        if not request or not request.FILES:
            return []
        gallery_files = request.FILES.getlist('gallery_files')
        if len(gallery_files) > 20:
            raise serializers.ValidationError({"gallery_files": "Maximum 20 images autorisées par envoi."})
        for f in gallery_files:
            validate_uploaded_image(f)
        return gallery_files

    def create(self, validated_data):
        tag_names = validated_data.pop("tag_names", [])
        request = self.context.get("request")
        gallery_files = self._validate_gallery_files(request)
        if request and request.user:
            validated_data["author"] = request.user
        
        post = super().create(validated_data)
        
        # Handle tags
        for name in tag_names:
            tag, _ = Tag.objects.get_or_create(name=name)
            post.tags.add(tag)
            
        # Handle gallery images from request.FILES
        for f in gallery_files:
            PostImage.objects.create(post=post, image=f)

        return post

    def update(self, instance, validated_data):
        tag_names = validated_data.pop("tag_names", None)
        request = self.context.get("request")
        gallery_files = self._validate_gallery_files(request)
        
        post = super().update(instance, validated_data)
        
        if tag_names is not None:
            post.tags.clear()
            for name in tag_names:
                tag, _ = Tag.objects.get_or_create(name=name)
                post.tags.add(tag)
        
        # Handle gallery updates (targeted addition and removal)
        if request:
            # 1. Remove specific images if delete_ids provided
            delete_ids = request.data.getlist('delete_gallery_ids') if hasattr(request.data, 'getlist') else request.data.get('delete_gallery_ids', [])
            if delete_ids:
                instance.gallery.filter(id__in=delete_ids).delete()
            
            # 2. Add new files from gallery_files
            for f in gallery_files:
                PostImage.objects.create(post=instance, image=f)
                
        return post
