"""The highlighter palette, as the toolbar reads it."""

from rest_framework import serializers

from study.models import AnnotationPurpose


class AnnotationPurposeSerializer(serializers.ModelSerializer):
    class Meta:
        model = AnnotationPurpose
        # Explicit, never '__all__'. The old server's '__all__' is exactly how a
        # payload grew keys nobody asked for and how dropping a column became a
        # frontend-visible event. These six are the whole palette.
        fields = ["id", "order_key", "purpose", "tooltype", "name", "color"]
