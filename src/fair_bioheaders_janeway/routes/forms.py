# MPL-2.0
"""Django forms for form-generated metadata (#15 bounded slice).

These forms collect supplied/generated metadata in the plugin. Shared FH
semantic validation is performed through supported Tools-Python APIs in the
worker/service path, not by duplicating semantic rules here.
"""

from __future__ import annotations

from django import forms


class FormGeneratedMetadataForm(forms.Form):
    """Minimal form-generated metadata capture.

    This is intentionally bounded: it captures metadata needed for route
    orchestration tests and records that metadata was form-generated. Field
    expansion follows the supported FH contract/profile; unsupported/unknown
    fields must not be silently fabricated.
    """

    schema_version = forms.CharField(max_length=64)
    record_id = forms.CharField(max_length=255)
    title = forms.CharField(max_length=500, required=False)
    description = forms.CharField(widget=forms.Textarea, required=False)
    # Explicit provenance: form-generated metadata has no optional verified badge.
    metadata_source = forms.CharField(initial="generated_form", widget=forms.HiddenInput)

    def clean_metadata_source(self):
        value = self.cleaned_data["metadata_source"]
        if value != "generated_form":
            raise forms.ValidationError("form-generated metadata must declare generated_form provenance")
        return value
