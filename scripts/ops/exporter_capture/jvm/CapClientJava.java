// The application of the jvm capture for prometheus/client_java
// (scripts/ops/exporter_capture/jvm.sh): client_java's JvmMetrics, served on
// /metrics, while the main thread makes garbage and asks for GCs (run.sh makes
// them G1 concurrent cycles).
import com.sun.net.httpserver.HttpServer;
import java.io.ByteArrayOutputStream;
import java.net.InetSocketAddress;
import java.util.concurrent.Callable;

public class CapClientJava {
  public static void main(String[] args) throws Exception {
    Callable<byte[]> scrape = clientJava();
    HttpServer http = HttpServer.create(new InetSocketAddress(Integer.parseInt(args[0])), 0);
    http.createContext("/metrics", ex -> {
      byte[] body;
      try { body = scrape.call(); } catch (Exception e) { throw new java.io.IOException(e); }
      ex.sendResponseHeaders(200, body.length);
      try (var out = ex.getResponseBody()) { out.write(body); }
    });
    http.start();
    byte[][] junk = new byte[200][];
    for (long i = 0; ; i++) {
      junk[(int) (i % 200)] = new byte[100_000];
      if (i % 20_000 == 0) { System.gc(); Thread.sleep(200); }
    }
  }

  static Callable<byte[]> clientJava() {
    var registry = new io.prometheus.metrics.model.registry.PrometheusRegistry();
    io.prometheus.metrics.instrumentation.jvm.JvmMetrics.builder().register(registry);
    var writer = new io.prometheus.metrics.expositionformats.PrometheusTextFormatWriter(false);
    return () -> {
      var out = new ByteArrayOutputStream();
      writer.write(out, registry.scrape());
      return out.toByteArray();
    };
  }
}
