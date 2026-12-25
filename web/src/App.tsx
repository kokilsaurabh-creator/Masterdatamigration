import { Navigate, Route, Routes } from "react-router-dom";
import { useAuth } from "./lib/auth";
import { AppShell } from "./components/AppShell";
import { Spinner } from "./components/ui";
import { Login } from "./pages/Login";
import { Projects } from "./pages/Projects";
import { Workspace } from "./pages/Workspace";
import { Admin } from "./pages/Admin";

export function App() {
  const { user, ready } = useAuth();
  if (!ready) return <div className="auth"><Spinner /></div>;
  if (!user) return <Login />;
  return (
    <Routes>
      <Route element={<AppShell />}>
        <Route index element={<Projects />} />
        <Route path="p/:project/:master" element={<Workspace />} />
        <Route path="p/:project/:master/:tab" element={<Workspace />} />
        <Route path="admin" element={<Navigate to="/admin/users" replace />} />
        <Route path="admin/:tab" element={<Admin />} />
        <Route path="*" element={<Navigate to="/" replace />} />
      </Route>
    </Routes>
  );
}
