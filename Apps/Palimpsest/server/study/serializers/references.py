"""
The three reference serializers, and the one piece of write logic they share.

A note, a question-and-answer and a conversation each carry a `references` list,
and the frontend edits that list **by sending the whole list back** on a PATCH of
the parent -- see WorkspaceHeader.vue's handleReferenceAction, which appends to
`allRefs` and PATCHes the result. So the parent serializer has to reconcile a
submitted list against the stored one: update what came back with an id, create
what came back without, and delete what did not come back at all.

The old server wrote that reconciliation out three times, once per parent, and
the three copies were identical but for a field name. Here it is one mixin. That
is the only liberty taken with the payload contract -- which is to say none, the
behaviour is the same.
"""

from rest_framework import serializers


class LibraryReferenceSerializer(serializers.ModelSerializer):
    """
    The shared shape of a reference: a pointer, a pin, and an order.

    Two details are contract rather than taste:

      * **`id` is declared writable and not required.** It is how an incoming
        list says "this entry is the stored one, updated" rather than "this entry
        is new". Without it every PATCH of a parent would delete and recreate
        every reference, and every reference id the frontend holds would go
        stale.

      * **The parent foreign key is not required.** A nested entry already knows
        its parent from the URL or from the object being written, and the
        frontend does not send it.

    `title` is the parent's title, and only when the caller asked for it with
    `?ref_title=1`. Null otherwise -- not absent, because the old server emitted
    the key either way and a payload diff would show it.
    """

    id = serializers.IntegerField(required=False)
    title = serializers.SerializerMethodField()

    #: The attribute on the reference that leads back to its parent, and the
    #: attribute on that parent that holds the title. Set by each subclass.
    parent_field = None

    def get_title(self, obj):
        if not self.context.get("ref_title"):
            return None
        parent = getattr(obj, self.parent_field, None)
        return getattr(parent, "title", None) if parent else None


class NestedReferencesMixin:
    """
    Writes a parent together with its `references` list.

    Expects three things from the serializer it is mixed into: a `references`
    field declared as a nested many-serializer, `Meta.model`, and
    `references_parent_field` naming the foreign key on the reference that points
    back at the parent.

    `references` absent from the payload and `references: []` mean different
    things, and that difference is load-bearing: absent means "do not touch the
    references" -- which is what a PATCH of a title sends -- while an empty list
    means "there are none now", and deletes them. Reading a missing key as an
    empty list would silently drop a reader's references every time they renamed
    a note.
    """

    #: The foreign key on the reference model that names its parent.
    references_parent_field = None

    def _reference_model(self):
        return self.fields["references"].child.Meta.model

    def _clean(self, ref_data):
        """One submitted entry, minus the two keys the caller does not own."""
        data = dict(ref_data)
        data.pop("id", None)
        data.pop(self.references_parent_field, None)
        return data

    def create(self, validated_data):
        references_data = validated_data.pop("references", [])
        instance = self.Meta.model.objects.create(**validated_data)
        model = self._reference_model()
        for ref_data in references_data:
            model.objects.create(
                **{self.references_parent_field: instance}, **self._clean(ref_data)
            )
        return instance

    def update(self, instance, validated_data):
        references_data = validated_data.pop("references", None)

        for attr, value in validated_data.items():
            setattr(instance, attr, value)
        instance.save()

        if references_data is None:
            # Not mentioned, so not touched. See the class docstring.
            return instance

        model = self._reference_model()
        existing = {ref.id: ref for ref in instance.references.all()}
        kept = set()

        for ref_data in references_data:
            ref_id = ref_data.get("id")
            fields = self._clean(ref_data)
            if ref_id in existing:
                ref = existing[ref_id]
                for attr, value in fields.items():
                    setattr(ref, attr, value)
                ref.save()
                kept.add(ref_id)
            else:
                # An id that names nothing stored is treated as a new entry
                # rather than an error: the list is a desired state, not a diff.
                created = model.objects.create(
                    **{self.references_parent_field: instance}, **fields
                )
                kept.add(created.id)

        for ref_id, ref in existing.items():
            if ref_id not in kept:
                ref.delete()

        return instance
