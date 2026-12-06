from django.urls import path

from users import views

urlpatterns = [
    path("auth/csrf/", views.Csrf.as_view()),
    path("auth/login/", views.Login.as_view()),
    path("auth/signup/", views.SignUp.as_view()),
    path("auth/logout/", views.Logout.as_view()),
    path("auth/password/", views.PasswordChange.as_view()),
    path("me/", views.Me.as_view()),
    path("accounts/", views.AccountNames.as_view()),
    path("staff/users/", views.Users.as_view()),
    path("staff/users/<str:username>/", views.Account.as_view()),
    path("staff/users/<str:username>/approve/", views.Approve.as_view()),
    path("staff/users/<str:username>/disable/", views.Disable.as_view()),
    path("staff/users/<str:username>/password/", views.PasswordReset.as_view()),
    path("staff/blocks/", views.Blocks.as_view()),
    path("staff/blocks/<int:block_id>/", views.Unblock.as_view()),
    path("vpn/profile/", views.VpnProfile.as_view()),
    path("vpn/profiles/", views.VpnProfiles.as_view()),
    path("staff/users/<str:username>/vpn/", views.VpnProfileFor.as_view()),
]
