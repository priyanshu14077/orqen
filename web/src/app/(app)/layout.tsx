import { TopBar } from "@/components";
import type { Tab } from "@/components/TopBar/TopBar";
import { ThemeDecor } from "@/components/ThemeDecor/ThemeDecor";
import { getTheme } from "@/lib/server/theme";
import { getMe } from "@/lib/server/viewer";

import styles from "./layout.module.css";

/**
 * The persistent frame: top bar with brand, numbered tabs and the signed-in handle.
 * The admin tab appears only for admins, but the admin route checks the role itself.
 */
export default async function AppLayout({ children }: { children: React.ReactNode }) {
  const [me, theme] = await Promise.all([getMe(), getTheme()]);
  const tabs: Tab[] = [
    { key: "problems", label: "problems", href: "/problems", match: "^/(problems|p/)" },
    { key: "judge", label: "judge", href: "/submissions", match: "^/(s/|submissions)" },
    { key: "contests", label: "contests", href: "/contests", match: "^/(contests|c/)" },
  ];
  if (me.role === "admin" || me.role === "setter") {
    tabs.push({ key: "admin", label: "admin", href: "/admin/rules", match: "^/admin" });
  }
  return (
    <div className={styles.shell}>
      <ThemeDecor initial={theme} />
      <a href="#main" className="sr-only">
        skip to content
      </a>
      <TopBar tabs={tabs} handle={me.handle} plan={me.plan_id} theme={theme} />
      <main id="main" className={styles.main}>
        {children}
      </main>
    </div>
  );
}
