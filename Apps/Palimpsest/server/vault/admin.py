"""
Library admin.

No ImportExportMixin. The old project wired django-import-export into nine
ModelResource classes that contained no logic at all -- just the stock CSV
buttons -- and the seeding path here is a management command instead.
"""

from django.contrib import admin

from vault.models import Author, Book, Topic


@admin.register(Author)
class AuthorAdmin(admin.ModelAdmin):
    list_display = ["id", "abbrev", "full_name"]
    search_fields = ["full_name", "abbrev"]
    ordering = ["full_name"]


@admin.register(Topic)
class TopicAdmin(admin.ModelAdmin):
    list_display = ["id", "path", "name", "library_code"]
    search_fields = ["name", "library_code"]
    ordering = ["path"]


@admin.register(Book)
class BookAdmin(admin.ModelAdmin):
    list_display = ["id", "machine_name", "title", "by_author", "published", "abbrev"]
    list_filter = ["language", "topics"]
    search_fields = ["title", "abbrev", "machine_name"]
    list_select_related = ["by_author"]
    filter_horizontal = ["by_authors", "topics"]
    ordering = ["by_author__abbrev", "-published", "title"]
