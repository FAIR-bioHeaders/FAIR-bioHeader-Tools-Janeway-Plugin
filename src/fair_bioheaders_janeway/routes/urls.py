# MPL-2.0
from django.urls import path

from . import views

app_name = "fhj_routes"

urlpatterns = [
    path("article/<int:submission_id>/", views.article_demo, name="article_demo"),
]
