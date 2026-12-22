import com.ramussoft.common.Engine;
import com.ramussoft.common.PluginFactory;
import com.ramussoft.core.impl.FileIEngineImpl;
import com.ramussoft.database.MemoryDatabase;
import com.ramussoft.idef0.IDEF0Plugin;
import com.ramussoft.idef0.NDataPluginFactory;
import com.ramussoft.idef0.attribute.SectorBorderPersistent;
import com.ramussoft.pb.DataPlugin;
import com.ramussoft.pb.Function;
import com.ramussoft.pb.Sector;
import com.ramussoft.pb.print.PIDEF0painter;

import java.awt.Dimension;
import java.io.File;
import java.io.IOException;
import java.net.URI;
import java.nio.file.Files;
import java.nio.file.Path;
import java.nio.file.StandardOpenOption;
import java.text.SimpleDateFormat;
import java.util.ArrayList;
import java.util.Arrays;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Locale;
import java.util.Map;

/** Headless Ramus 2.x round trip. Run with a full local-client JAR on the classpath. */
public class RamusCheck {
    private final Map<String, List<?>> snapshot = new LinkedHashMap<>();
    private final List<Diagram> diagrams = new ArrayList<>();

    private record Diagram(DataPlugin model, Function owner, long id) {
        void render(Path output) throws IOException {
            var painter = new PIDEF0painter(owner, new Dimension(1601, 1200), model);
            Path png = output.resolve("diagram-" + id + ".png");
            try (var out = Files.newOutputStream(png, StandardOpenOption.CREATE_NEW)) {
                painter.writeToStream(out, PIDEF0painter.PNG_FORMAT);
            }
        }
    }

    private long block(DataPlugin model, Function f, boolean root) {
        long id = f.getElement().getId();
        // The root is a sheet, not a box. NFunction.getBounds() would create
        // defaults and clear its visual data if the rectangle is absent.
        List<Double> bounds = List.of();
        if (!root) {
            var box = f.getBounds();
            bounds = List.of(box.getX(), box.getY(), box.getWidth(), box.getHeight());
        }
        var children = new ArrayList<Long>(f.getChildCount());
        if (f.getChildCount() != 0) diagrams.add(new Diagram(model, f, id));
        for (int i = 0; i < f.getChildCount(); i++) {
            children.add(block(model, (Function) f.getChildAt(i), false));
        }
        snapshot.put("function " + id, Arrays.asList(f.getNativeName(), f.getName(), f.getLink(),
                f.getType(), f.getDecompositionType(), f.getPageSize(), children,
                bounds, Arrays.toString(f.getSectorData())));
        return id;
    }

    private static List<?> border(Object value) {
        if (value == null) return List.of(); // A tunnel can have only one persisted end.
        var b = (SectorBorderPersistent) value;
        return Arrays.asList(b.getBorderType(), b.getFunction(), b.getFunctionType(), b.getCrosspoint(), b.getTunnelSoft());
    }

    private void sector(Engine engine, Sector s) {
        long id = s.getGlobalId().getLocalId();
        var element = engine.getElement(id);
        var label = s.getSectorProperties();
        var points = s.getSectorPointPersistents().stream().map(p -> List.of(
                p.getPosition(), p.getPointType(), p.getXPosition(), p.getYPosition(),
                p.getXOrdinateId(), p.getYOrdinateId())).toList();
        snapshot.put("sector " + id, Arrays.asList(
                engine.getAttribute(element, IDEF0Plugin.getSectorFunctionAttribute(engine)),
                engine.getAttribute(element, IDEF0Plugin.getSectorStreamAttribute(engine)),
                border(engine.getAttribute(element, IDEF0Plugin.getSectorBorderStartAttribute(engine))),
                border(engine.getAttribute(element, IDEF0Plugin.getSectorBorderEndAttribute(engine))),
                points, s.getName(), s.getAlternativeText(), s.isShowText(), s.getCreateState(), s.getCreatePos(),
                label.getTextX(), label.getTextY(), label.getTextWidth(), label.getTextHieght(),
                label.getShowText(), label.getShowTilda(), label.getTildaPos()));
    }

    private void capture(MemoryDatabase db) {
        var engine = db.getEngine(null);
        for (var q : IDEF0Plugin.getBaseQualifiers(engine)) {
            var model = NDataPluginFactory.getDataPlugin(q, engine, db.getAccessRules(null));
            var root = model.getBaseFunction();
            snapshot.put("model " + q.getId(), Arrays.asList(q.getName(), root.getProjectOptions().getProjectName(),
                    block(model, root, true)));
        }
        if (diagrams.isEmpty()) throw new IllegalStateException("No diagrams in the model");
        // Streams and sectors are shared by all model qualifiers, including unused streams.
        var data = NDataPluginFactory.getExistingDataPlugin(engine);
        for (var row : data.getStreamsRowSet().getAllRows()) {
            snapshot.put("stream " + row.getElementId(), Arrays.asList(row.getNameObject(), row.getName()));
        }
        for (var s : data.getAllSectors()) sector(engine, s);
    }

    private static Map<String, List<?>> load(Path source, Path home, Path output) throws IOException {
        var db = new MemoryDatabase(true) {
            @Override protected File getFile() { return source.toFile(); }

            @Override protected FileIEngineImpl createFileIEngine(PluginFactory factory)
                    throws IOException, ClassNotFoundException {
                return new FileIEngineImpl(0, template, factory, Files.createTempDirectory(home, "session-").toString());
            }
        };
        var file = (FileIEngineImpl) db.getEngine(null).getDeligate();
        try {
            var check = new RamusCheck();
            check.capture(db);
            if (output != null) {
                file.saveToFile(output.resolve("roundtrip.rsf").toFile());
                for (var diagram : check.diagrams) diagram.render(output);
            }
            return check.snapshot;
        } finally {
            try { file.close(); } finally { db.close(); }
        }
    }

    private static void run(String[] args) throws IOException, ReflectiveOperationException {
        if (args.length != 2) throw new IllegalArgumentException("Expected: model and new output directory as file URIs");
        if (Boolean.getBoolean("ramus.legacyDates")) {
            // Ramus 2.0 reads and writes JDK 8 short dates. Newer clients need not expose this field.
            Class.forName("com.ramussoft.core.impl.XMLToTable").getField("DATE_FORMAT")
                    .set(null, new SimpleDateFormat("M/d/yy h:mm a", Locale.ENGLISH));
        }
        Path input = Path.of(URI.create(args[0])).toRealPath();
        Path output = Files.createDirectory(Path.of(URI.create(args[1])));
        Path home = Files.createDirectory(output.resolve("home"));
        System.setProperty("java.awt.headless", "true");
        for (String key : List.of("user.home", "user.ramus.options", "java.io.tmpdir",
                "java.util.prefs.userRoot", "java.util.prefs.systemRoot")) System.setProperty(key, home.toString());

        var original = load(input, home, output);
        var saved = load(output.resolve("roundtrip.rsf"), home, null);
        for (var entry : original.entrySet()) {
            if (!entry.getValue().equals(saved.get(entry.getKey()))) {
                throw new IllegalStateException("Changed or lost after saving: " + entry.getKey());
            }
        }
        if (saved.size() != original.size()) throw new IllegalStateException("Extra objects after saving");
        System.out.println("Ramus OK: " + saved.size() + " objects unchanged; PNG and roundtrip.rsf in " + output);
    }

    public static void main(String[] args) {
        try {
            run(args);
        } catch (Exception | LinkageError error) {
            System.err.println("Ramus check failed: " + error);
            if (Boolean.getBoolean("ramus.legacyDates") && error.toString().contains("FileVersionException")) {
                System.err.println("Use --jar with a compatible Ramus client, e.g. 2.0.2 for IDEF0.TextLabel.");
            }
            System.exit(1);
        }
        System.exit(0); // Stop Ramus background render workers.
    }
}
