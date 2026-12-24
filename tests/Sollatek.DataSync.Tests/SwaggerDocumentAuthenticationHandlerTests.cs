using System.Net;
using Platform.ApiClient;
using Platform.ApiClient.Base;
using Sollatek.DataSync.Sync;

namespace Sollatek.DataSync.Tests;

public sealed class SwaggerDocumentAuthenticationHandlerTests
{
    [Theory]
    [InlineData("https://api.example.test/swagger/data-v1/swagger.json", "Bearer document-token")]
    [InlineData("https://other.example.test/swagger/data-v1/swagger.json", null)]
    [InlineData("http://api.example.test/swagger/data-v1/swagger.json", null)]
    public async Task SendAsync_SignsInOnlyForTheConfiguredApi(string url, string? expected)
    {
        var recorder = new Recorder();
        using var client = new HttpClient(new SwaggerDocumentAuthenticationHandler(
            new TokenCache(), new Identity(), new ClientSettings("https://api.example.test/"))
        {
            InnerHandler = recorder
        });

        using var response = await client.GetAsync(url);

        Assert.Equal(expected, recorder.Authorization);
    }

    private sealed class Identity : IIdentityServerClient
    {
        public Task<string> RequestClientCredentialsTokenAsync(CancellationToken cancellationToken) =>
            Task.FromResult("document-token");
    }

    private sealed class Recorder : HttpMessageHandler
    {
        public string? Authorization { get; private set; }

        protected override Task<HttpResponseMessage> SendAsync(
            HttpRequestMessage request,
            CancellationToken cancellationToken)
        {
            Authorization = request.Headers.Authorization?.ToString();
            return Task.FromResult(new HttpResponseMessage(HttpStatusCode.OK));
        }
    }
}
