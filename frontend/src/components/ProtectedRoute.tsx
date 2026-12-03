import { Link, Navigate, Outlet } from "react-router-dom";
import { useAuth } from "@/app/AuthContext";
import { AccessDeniedCard } from "@/components/StateFeedback";
import { buttonVariants, Button, Skeleton } from "@/components/ui";
import type { UserRole } from "@/types/api";

export function ProtectedRoute({ allowedRole }: { allowedRole: UserRole }) {
  const { user, isLoadingSession, logout } = useAuth();

  if (isLoadingSession) {
    return (
      <div className="flex min-h-screen items-center justify-center bg-background p-6">
        <div className="w-full max-w-md space-y-3">
          <Skeleton className="h-6 w-48" />
          <Skeleton className="h-24 w-full" />
        </div>
      </div>
    );
  }

  if (!user) {
    return <Navigate to={allowedRole === "admin" ? "/login/admin" : "/login/employee"} replace />;
  }

  if (user.role !== allowedRole) {
    const homePath = user.role === "admin" ? "/admin/overview" : "/employee/chat";
    return (
      <div className="flex min-h-screen items-center justify-center bg-background p-6">
        <AccessDeniedCard
          title="Unauthorized Workspace"
          message={`Your account role (${user.role}) cannot access the ${allowedRole} portal.`}
          action={
            <div className="flex flex-wrap justify-center gap-2">
              <Link to={homePath} className={buttonVariants({ variant: "default" })}>
                Go to your workspace
              </Link>
              <Button variant="outline" onClick={() => void logout()}>
                Sign out
              </Button>
            </div>
          }
        />
      </div>
    );
  }

  return <Outlet />;
}
