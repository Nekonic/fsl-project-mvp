from drf_spectacular.utils import OpenApiParameter, PolymorphicProxySerializer, extend_schema
from rest_framework import status
from rest_framework.permissions import AllowAny
from rest_framework.response import Response
from rest_framework.views import APIView

from training.content import problems as service
from training.content import checks, serializers, trials, wargames
from users import permissions

CATALOG = ["catalog"]
STAFF = ["staff"]


def stored(problem) -> dict:
    return serializers.StoredDocument(service.document(problem)).data


def signed_in_or_visitor(signed_in, visitor):
    return PolymorphicProxySerializer(component_name=f"{signed_in.__name__}OrVisitor", serializers=[signed_in, visitor],
                                      resource_type_field_name=None, many=True)


class Problems(APIView):
    permission_classes = [AllowAny]

    @extend_schema(tags=CATALOG, operation_id="problems",
                   responses=signed_in_or_visitor(serializers.LearnerProblemSummary, serializers.VisitorProblem))
    def get(self, request):
        shown = serializers.LearnerProblemSummary if request.user.is_authenticated else serializers.VisitorProblem
        return Response(shown(service.published(), many=True).data)


class LearnerWargames(APIView):
    permission_classes = [AllowAny]

    @extend_schema(tags=CATALOG, operation_id="wargames",
                   responses=signed_in_or_visitor(serializers.LearnerWargame, serializers.VisitorWargame))
    def get(self, request):
        shown = serializers.LearnerWargame if request.user.is_authenticated else serializers.VisitorWargame
        return Response(shown(service.wargames_shown_to(request.user), many=True).data)


class OneProblem(APIView):
    @extend_schema(tags=CATALOG, responses=serializers.LearnerProblem, operation_id="problem")
    def get(self, request, problem_id: int):
        found = service.problem(problem_id) if request.user.is_staff else service.published_problem(problem_id)
        return Response(serializers.LearnerProblem(found).data)


class StaffProblems(APIView):
    permission_classes = [permissions.IsStaff]

    @extend_schema(tags=STAFF, responses=serializers.StaffProblem(many=True), operation_id="staff_problems")
    def get(self, request):
        return Response(serializers.StaffProblem(service.problems(), many=True).data)

    @extend_schema(tags=STAFF, request=serializers.Document, responses={201: serializers.StoredDocument},
                   operation_id="staff_problem_create")
    def post(self, request):
        problem = service.save_document(request.data, author=request.user)
        return Response(stored(problem), status=status.HTTP_201_CREATED)


class StaffProblem(APIView):
    permission_classes = [permissions.IsStaff]

    @extend_schema(tags=STAFF, responses=serializers.StoredDocument, operation_id="staff_problem")
    def get(self, request, problem_id: int):
        return Response(stored(service.problem(problem_id)))

    @extend_schema(tags=STAFF, request=serializers.RevisedDocument, responses=serializers.StoredDocument,
                   operation_id="staff_problem_update")
    def put(self, request, problem_id: int):
        given = request.data if isinstance(request.data, dict) else {}
        problem = service.save_document(request.data, given.get("base_revision"), problem_id=problem_id)
        return Response(stored(problem))

    @extend_schema(tags=STAFF, responses={204: None}, operation_id="staff_problem_delete")
    def delete(self, request, problem_id: int):
        service.delete_problem(problem_id)
        return Response(status=status.HTTP_204_NO_CONTENT)


class Export(APIView):
    permission_classes = [permissions.IsStaff]

    @extend_schema(tags=STAFF, responses=serializers.Document, operation_id="staff_problem_export")
    def get(self, request, problem_id: int):
        return Response(serializers.Document(service.export(problem_id)).data)


class Import(APIView):
    permission_classes = [permissions.IsStaff]

    @extend_schema(tags=STAFF, request=serializers.Document, responses={201: serializers.StoredDocument},
                   operation_id="staff_problem_import")
    def post(self, request):
        problem = service.import_document(request.data, author=request.user)
        return Response(stored(problem), status=status.HTTP_201_CREATED)


def stored_wargame(found) -> dict:
    return serializers.StoredWargame(wargames.document(found)).data


class Wargames(APIView):
    permission_classes = [permissions.IsStaff]

    @extend_schema(tags=STAFF, parameters=[serializers.WargamesQuery],
                   responses=serializers.StaffWargameLine(many=True), operation_id="staff_wargames")
    def get(self, request):
        asked = serializers.WargamesQuery(data=request.query_params)
        asked.is_valid(raise_exception=True)
        files = service.waf_files()
        return Response(serializers.StaffWargameLine(
            [{**wargames.summary(found), "deleted": found.deleted, "waf_files": files,
              "ids_rules": wargames.starting_ids_rules(found)}
             for found in wargames.listed(asked.validated_data["include_deleted"])], many=True).data)

    @extend_schema(tags=STAFF, request=serializers.WargameExport, responses={201: serializers.StoredWargame},
                   operation_id="staff_wargame_create")
    def post(self, request):
        return Response(stored_wargame(wargames.create(request.data, author=request.user)),
                        status=status.HTTP_201_CREATED)


class OneWargame(APIView):
    permission_classes = [permissions.IsStaff]

    @extend_schema(tags=STAFF, responses=serializers.StoredWargame, operation_id="staff_wargame")
    def get(self, request, wargame_id: str):
        return Response(stored_wargame(wargames.stored_wargame(wargame_id)))

    @extend_schema(tags=STAFF, request=serializers.RevisedWargame, responses=serializers.StoredWargame,
                   operation_id="staff_wargame_update")
    def put(self, request, wargame_id: str):
        given = request.data if isinstance(request.data, dict) else {}
        found = wargames.update(wargame_id, request.data, given.get("base_revision"), author=request.user)
        trials.version_saved(wargame_id)
        return Response(stored_wargame(found))

    @extend_schema(tags=STAFF, responses={204: None}, operation_id="staff_wargame_delete")
    def delete(self, request, wargame_id: str):
        checks.deleted(wargame_id)
        return Response(status=status.HTTP_204_NO_CONTENT)


class WargameExport(APIView):
    permission_classes = [permissions.IsStaff]

    @extend_schema(tags=STAFF, responses=serializers.WargameExport, operation_id="staff_wargame_export")
    def get(self, request, wargame_id: str):
        return Response(serializers.WargameExport(wargames.export(wargame_id)).data)


class WargameImport(APIView):
    permission_classes = [permissions.IsStaff]

    @extend_schema(tags=STAFF, request=serializers.WargameExport, responses={201: serializers.StoredWargame},
                   parameters=[OpenApiParameter("into", str, required=False)],
                   operation_id="staff_wargame_import")
    def post(self, request):
        found = wargames.import_document(request.data, author=request.user,
                                         into=request.query_params.get("into") or None)
        return Response(stored_wargame(found), status=status.HTTP_201_CREATED)


class WargameCheck(APIView):
    permission_classes = [permissions.IsStaff]

    @extend_schema(tags=STAFF, responses=serializers.WargameCheck, operation_id="staff_wargame_check_progress")
    def get(self, request, wargame_id: str):
        return Response(serializers.WargameCheck(checks.progress(wargame_id)).data)

    @extend_schema(tags=STAFF, request=None, responses={202: serializers.CheckStarted},
                   operation_id="staff_wargame_check")
    def post(self, request, wargame_id: str):
        held = checks.start(wargame_id, request.user)
        return Response(serializers.CheckStarted(held).data, status=status.HTTP_202_ACCEPTED)


class WargameRange(APIView):
    permission_classes = [permissions.IsStaff]

    @extend_schema(tags=STAFF, responses=serializers.TryRange, operation_id="staff_wargame_range_read")
    def get(self, request, wargame_id: str):
        return Response(serializers.TryRange(trials.read_range(wargame_id)).data)

    @extend_schema(tags=STAFF, request=None, responses={201: serializers.TryRange, 409: serializers.TryRange},
                   operation_id="staff_wargame_range")
    def post(self, request, wargame_id: str):
        shown, opened = trials.open_range(wargame_id, request.user)
        return Response(serializers.TryRange(shown).data,
                        status=status.HTTP_201_CREATED if opened else status.HTTP_409_CONFLICT)

    @extend_schema(tags=STAFF, responses={204: None}, operation_id="staff_wargame_range_close")
    def delete(self, request, wargame_id: str):
        trials.close_range(wargame_id)
        return Response(status=status.HTTP_204_NO_CONTENT)


class WargameTry(APIView):
    permission_classes = [permissions.IsStaff]

    @extend_schema(tags=STAFF, request=serializers.TryRequest, responses=serializers.TryAnswer,
                   operation_id="staff_wargame_try")
    def post(self, request, wargame_id: str):
        return Response(serializers.TryAnswer(trials.tried(wargame_id, request.data)).data)
