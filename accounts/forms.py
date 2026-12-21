from django.contrib.auth.forms import AuthenticationForm

from shared.forms import StyledForm


class LoginForm(StyledForm, AuthenticationForm):
    """Штатная форма входа Django с общими Bootstrap-классами."""
