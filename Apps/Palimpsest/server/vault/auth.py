"""
Token issuing.

This is DRF's obtain_auth_token plus one field. `is_staff` is the only reason
not to use the stock view: useAuth.ts stores it under `palimpsest_is_staff` and
the router gates the /admin area on it, so a stock token response would log the
owner in without admin access and look like a permissions bug.

Form-encoded, because that is what useAuth.ts posts.
"""

from rest_framework.authtoken.models import Token
from rest_framework.authtoken.serializers import AuthTokenSerializer
from rest_framework.response import Response
from rest_framework.views import APIView


class ObtainAuthTokenAndInfo(APIView):
    # Open by necessity: this is how a client gets its token in the first place.
    permission_classes = ()
    authentication_classes = ()
    throttle_classes = ()

    def post(self, request):
        serializer = AuthTokenSerializer(
            data=request.data, context={"request": request}
        )
        serializer.is_valid(raise_exception=True)
        user = serializer.validated_data["user"]
        token, _created = Token.objects.get_or_create(user=user)
        return Response({"token": token.key, "is_staff": user.is_staff})
