from django.middleware.gzip import GZipMiddleware


class ApiGZipMiddleware(GZipMiddleware):
    """بيضغط ردود الـ API بس (JSON و CSV). الصفحات اللي فيها CSRF مبنضغطهاش (حماية من هجوم BREACH)."""

    def process_response(self, request, response):
        if request.path.startswith('/api/') or request.path == '/api-token-auth/':
            return super().process_response(request, response)
        return response
