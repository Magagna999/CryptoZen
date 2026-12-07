import { Route, Routes } from "react-router-dom";
import { Shell } from "./components/layout";
import Dashboard from "./pages/Dashboard";
import WalletPage from "./pages/WalletPage";
import Markets from "./pages/Markets";
import Intelligence from "./pages/Intelligence";
import Agent from "./pages/Agent";
import PortfolioPage from "./pages/Portfolio";
import Transactions from "./pages/Transactions";
import Risk from "./pages/Risk";
import Analytics from "./pages/Analytics";
import SettingsPage from "./pages/Settings";

export default function App() {
  return (
    <Routes>
      <Route element={<Shell />}>
        <Route index element={<Dashboard />} />
        <Route path="wallet" element={<WalletPage />} />
        <Route path="markets" element={<Markets />} />
        <Route path="intelligence" element={<Intelligence />} />
        <Route path="agent" element={<Agent />} />
        <Route path="portfolio" element={<PortfolioPage />} />
        <Route path="transactions" element={<Transactions />} />
        <Route path="risk" element={<Risk />} />
        <Route path="analytics" element={<Analytics />} />
        <Route path="settings" element={<SettingsPage />} />
      </Route>
    </Routes>
  );
}
