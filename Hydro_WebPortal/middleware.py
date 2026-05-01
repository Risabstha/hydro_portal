class DebugHeadersMiddleware:
    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        response = self.get_response(request)
        # If it's a 400 response, add debugging info
        if response.status_code == 400:
            debug_info = f"""
            <html>
            <head><title>Debug Headers</title></head>
            <body>
                <h1>Request Headers</h1>
                <ul>
                    <li>HTTP_HOST: {request.META.get('HTTP_HOST', 'None')}</li>
                    <li>SERVER_NAME: {request.META.get('SERVER_NAME', 'None')}</li>
                    <li>SERVER_PORT: {request.META.get('SERVER_PORT', 'None')}</li>
                    <li>Host from get_host(): {request.get_host()}</li>
                </ul>
            </body>
            </html>
            """
            response.content = debug_info.encode('utf-8')
            response['Content-Type'] = 'text/html'
        return response
