package cl.kickoff.iva;

import android.app.Activity;
import android.content.Intent;
import android.content.pm.PackageManager;
import android.graphics.Color;
import android.net.Uri;
import android.os.Bundle;
import android.os.Message;
import android.view.View;
import android.webkit.CookieManager;
import android.webkit.ValueCallback;
import android.webkit.WebChromeClient;
import android.webkit.WebResourceRequest;
import android.webkit.WebSettings;
import android.webkit.WebView;
import android.webkit.WebViewClient;
import android.widget.FrameLayout;

import androidx.activity.OnBackPressedCallback;
import androidx.activity.result.ActivityResultLauncher;
import androidx.activity.result.contract.ActivityResultContracts;
import androidx.appcompat.app.AppCompatActivity;
import androidx.browser.customtabs.CustomTabsIntent;

import java.util.Arrays;
import java.util.List;

/**
 * KickoffIVA para Android — contenedor de confianza del sitio publicado.
 *
 * La app carga el sitio de KickoffIVA a pantalla completa con la identidad
 * de marca (negro carbón / ácido). Los dominios externos (login OAuth,
 * Webpay de Transbank para el pago con tarjeta) se abren en una pestaña
 * personalizada y vuelven a la app al terminar.
 */
public class MainActivity extends AppCompatActivity {

    private static final int NEGRO = Color.parseColor("#0C0C0A");
    private WebView web;
    private String siteUrl = "https://kickoffiva.cl/";
    private ValueCallback<Uri[]> fileCallback;

    /** Dominios que se abren fuera del WebView, en Custom Tab (OAuth + pagos). */
    private static final List<String> EXTERNOS = Arrays.asList(
            "webpay3g.transbank.cl",
            "webpay3gint.transbank.cl",
            "accounts.kimi.com",
            "kimi.com"
    );

    private final ActivityResultLauncher<Intent> filePicker =
            registerForActivityResult(new ActivityResultContracts.StartActivityForResult(), result -> {
                if (fileCallback == null) return;
                Uri[] uris = null;
                if (result.getResultCode() == Activity.RESULT_OK && result.getData() != null) {
                    String data = result.getData().getDataString();
                    if (data != null) uris = new Uri[]{Uri.parse(data)};
                }
                fileCallback.onReceiveValue(uris);
                fileCallback = null;
            });

    @Override
    protected void onCreate(Bundle savedInstanceState) {
        super.onCreate(savedInstanceState);

        try {
            siteUrl = getPackageManager()
                    .getActivityInfo(getComponentName(), PackageManager.GET_META_DATA)
                    .metaData.getString("cl.kickoff.iva.SITE_URL", siteUrl);
        } catch (Exception ignored) {
            // fallback al dominio por defecto
        }

        getWindow().setStatusBarColor(NEGRO);
        getWindow().setNavigationBarColor(NEGRO);

        FrameLayout root = new FrameLayout(this);
        root.setBackgroundColor(NEGRO);
        web = new WebView(this);
        root.addView(web, new FrameLayout.LayoutParams(-1, -1));
        setContentView(root);

        configurarWebView();

        if (savedInstanceState != null) {
            web.restoreState(savedInstanceState);
        } else {
            Uri destino = getIntent().getData();
            web.loadUrl(destino != null ? destino.toString() : siteUrl);
        }

        getOnBackPressedDispatcher().addCallback(this, new OnBackPressedCallback(true) {
            @Override
            public void handleOnBackPressed() {
                if (web.canGoBack()) web.goBack(); else finish();
            }
        });
    }

    private void configurarWebView() {
        WebSettings s = web.getSettings();
        s.setJavaScriptEnabled(true);
        s.setDomStorageEnabled(true);
        s.setDatabaseEnabled(true);
        s.setMediaPlaybackRequiresUserGesture(true);
        s.setSupportMultipleWindows(false);
        s.setLoadWithOverviewMode(true);
        s.setUseWideViewPort(true);
        CookieManager.getInstance().setAcceptThirdPartyCookies(web, true);

        web.setWebViewClient(new WebViewClient() {
            @Override
            public boolean shouldOverrideUrlLoading(WebView view, WebResourceRequest req) {
                Uri uri = req.getUrl();
                String host = uri.getHost() == null ? "" : uri.getHost();

                // Links del propio sitio: dentro del WebView
                String siteHost = Uri.parse(siteUrl).getHost();
                if (host.equals(siteHost)) return false;

                // mailto: y tel: a las apps nativas
                if ("mailto".equals(uri.getScheme()) || "tel".equals(uri.getScheme())) {
                    startActivity(new Intent(Intent.ACTION_VIEW, uri));
                    return true;
                }

                // OAuth y Webpay: pestaña personalizada fuera del WebView
                if (EXTERNOS.stream().anyMatch(host::contains)) {
                    new CustomTabsIntent.Builder()
                            .setToolbarColor(NEGRO)
                            .build()
                            .launchUrl(MainActivity.this, uri);
                    return true;
                }

                // Cualquier otro destino https también se abre fuera (seguridad)
                if ("https".equals(uri.getScheme())) {
                    new CustomTabsIntent.Builder()
                            .setToolbarColor(NEGRO)
                            .build()
                            .launchUrl(MainActivity.this, uri);
                    return true;
                }
                return true;
            }
        });

        web.setWebChromeClient(new WebChromeClient() {
            // Selector de archivos (antecedentes de gestiones, certificado .pfx)
            @Override
            public boolean onShowFileChooser(WebView v, ValueCallback<Uri[]> cb, FileChooserParams p) {
                fileCallback = cb;
                Intent i = new Intent(Intent.ACTION_GET_CONTENT);
                i.addCategory(Intent.CATEGORY_OPENABLE);
                i.setType("*/*");
                filePicker.launch(Intent.createChooser(i, "Sube tu archivo"));
                return true;
            }

            // Ventanas emergentes (target=_blank) se redirigen al mismo WebView
            @Override
            public boolean onCreateWindow(WebView view, boolean isDialog, boolean isUserGesture, Message resultMsg) {
                WebView temp = new WebView(MainActivity.this);
                temp.setWebViewClient(new WebViewClient() {
                    @Override
                    public boolean shouldOverrideUrlLoading(WebView v, WebResourceRequest req) {
                        web.loadUrl(req.getUrl().toString());
                        return true;
                    }
                });
                ((WebView.WebViewTransport) resultMsg.obj).setWebView(temp);
                resultMsg.sendToTarget();
                return true;
            }
        });
    }

    @Override
    protected void onNewIntent(Intent intent) {
        super.onNewIntent(intent);
        // Retorno de Digital Asset Links (p. ej. /app tras login)
        Uri destino = intent.getData();
        if (destino != null) web.loadUrl(destino.toString());
    }

    @Override
    protected void onSaveInstanceState(Bundle outState) {
        super.onSaveInstanceState(outState);
        web.saveState(outState);
    }
}
