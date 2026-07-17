from django.urls import path

from portfolio import views


app_name = "portfolio"
urlpatterns = [
    path("", views.index, name="index"),
    path("api/health", views.health, name="health"),
    path("api/session", views.session_view, name="session"),
    path("api/messages", views.messages, name="messages"),
]
