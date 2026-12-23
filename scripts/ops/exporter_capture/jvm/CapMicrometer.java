// The application of the jvm capture for Micrometer (scripts/ops/exporter_capture/jvm.sh):
// the JVM binders Spring Boot Actuator registers (memory, GC, threads) on a
// Prometheus registry, served on /metrics, while the main thread makes garbage
// and asks for GCs (run.sh makes them G1 concurrent cycles).
import com.sun.net.httpserver.HttpServer;
import java.io.ByteArrayOutputStream;
import java.net.InetSocketAddress;
import java.util.concurrent.Callable;

public class CapMicrometer {
  public static void main(String[] args) throws Exception {
    Callable<byte[]> scrape = micrometer();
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

  static Callable<byte[]> micrometer() {
    var registry = new io.micrometer.prometheusmetrics.PrometheusMeterRegistry(
        io.micrometer.prometheusmetrics.PrometheusConfig.DEFAULT);
    new io.micrometer.core.instrument.binder.jvm.JvmMemoryMetrics().bindTo(registry);
    new io.micrometer.core.instrument.binder.jvm.JvmGcMetrics().bindTo(registry);
    new io.micrometer.core.instrument.binder.jvm.JvmThreadMetrics().bindTo(registry);
    new io.micrometer.core.instrument.binder.jvm.JvmThreadDeadlockMetrics().bindTo(registry);
    new io.micrometer.core.instrument.binder.system.FileDescriptorMetrics().bindTo(registry);
    return () -> registry.scrape().getBytes(java.nio.charset.StandardCharsets.UTF_8);
  }
}
