#nullable enable

using System.Net.Http.Headers;
using Platform.ApiClient;
using Platform.ApiClient.Base;

namespace Sollatek.DataSync.Sync;

/// <summary>
/// Signs in to download the API's Swagger documents with the client that the data requests use.
/// A document configured on another host is requested without credentials.
/// </summary>
public sealed class SwaggerDocumentAuthenticationHandler(
    TokenCache tokenCache,
    IIdentityServerClient identityServerClient,
    IClientSettings settings) : DelegatingHandler
{
    public const string ClientName = "SwaggerDocuments";

    private readonly Uri _apiUrl = new(settings.BaseUrl, UriKind.Absolute);

    protected override async Task<HttpResponseMessage> SendAsync(
        HttpRequestMessage request,
        CancellationToken cancellationToken)
    {
        if (Uri.Compare(request.RequestUri, _apiUrl, UriComponents.SchemeAndServer, UriFormat.Unescaped,
                StringComparison.OrdinalIgnoreCase) == 0)
        {
            var accessToken = tokenCache.IsValid()
                ? tokenCache.AccessToken
                : await identityServerClient.RequestClientCredentialsTokenAsync(cancellationToken);
            request.Headers.Authorization = new AuthenticationHeaderValue("Bearer", accessToken);
        }

        return await base.SendAsync(request, cancellationToken);
    }
}
