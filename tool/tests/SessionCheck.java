import com.ramussoft.common.Engine;
import com.ramussoft.common.Metadata;
import com.ramussoft.gui.common.GUIFramework;
import com.ramussoft.idef0.OpenDiagram;
import com.ramussoft.local.Main;
import com.ramussoft.pb.idef.frames.IDEFPanel;

import java.awt.Container;
import java.io.File;
import javax.swing.JFrame;
import javax.swing.SwingUtilities;

/** Exercise Runner's session restore and navigate inside the restored tab. */
public class SessionCheck extends Main {
    public static void main(String[] args) {
        var source = new File(args[0]);
        for (String key : new String[]{"user.home", "user.ramus.options", "java.io.tmpdir",
                "java.util.prefs.userRoot", "java.util.prefs.systemRoot"}) {
            System.setProperty(key, source.getAbsoluteFile().getParent());
        }
        Metadata.HIDE_SPLASH = true;
        new SessionCheck().open(source);
    }

    @Override protected void beforeMainFrameShow(JFrame frame) {
        frame.setAutoRequestFocus(false);
    }

    private static IDEFPanel visibleDiagram(Container parent) {
        for (var child : parent.getComponents()) {
            if (!child.isShowing()) continue;
            if (child instanceof IDEFPanel panel) return panel;
            if (child instanceof Container container) {
                var panel = visibleDiagram(container);
                if (panel != null) return panel;
            }
        }
        return null;
    }

    @Override protected void postShowVisibaleMainFrame(Engine engine, GUIFramework gui) {
        super.postShowVisibaleMainFrame(engine, gui);
        SwingUtilities.invokeLater(() -> {
            var tabs = gui.getTabViews();
            var panel = visibleDiagram(gui.getMainFrame());
            System.out.println("Tabs on open: " + tabs.size());
            if (tabs.size() != 1 || panel == null) System.exit(1);
            var tab = tabs.get(0);
            var diagram = (OpenDiagram) tab.getOpenAction().getValue();
            System.out.println("Model: " + diagram.getQualifier().getName());
            var area = panel.getMovingArea();
            var root = area.getDataPlugin().getBaseFunction();
            if (!root.equals(area.getActiveFunction())) System.exit(1);
            var block = root.getRealChildAt(0);
            if (block.getRealChildCount() > 0) {
                panel.down();
                if (!block.equals(area.getActiveFunction()) || gui.getTabViews().size() != 1) System.exit(1);
                System.out.println("Decomposition: " + block.getElement().getId());
                panel.up();
            }
            System.exit(root.equals(area.getActiveFunction()) && gui.getTabViews().equals(tabs)
                    && panel.isShowing() ? 0 : 1);
        });
    }
}
