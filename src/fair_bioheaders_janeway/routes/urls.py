# MPL-2.0
from django.urls import path

from . import views

app_name = "fhj_routes"

urlpatterns = [
    path("article/<int:submission_id>/", views.article_demo, name="article_demo"),
    # Janeway-native article download (article_sidebar); bound to exact revision
    path("article/<int:article_id>/fh-download/<str:fmt>/<str:revision>", views.fh_download, name="fh_download"),
    path("article/<int:article_id>/fh-approve", views.fh_approve, name="fh_approve"),
    path("article/<int:article_id>/fh-invalidate", views.fh_invalidate, name="fh_invalidate"),
]
