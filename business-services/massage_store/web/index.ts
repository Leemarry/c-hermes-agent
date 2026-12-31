import type React from "react";
import type { BizPageProps } from "./types";
import DevicesPage from "./DevicesPage";
import TicketsPage from "./TicketsPage";
import InspectionsPage from "./InspectionsPage";
import TherapistsPage from "./TherapistsPage";
import DashboardPage from "./DashboardPage";

export const pages: Record<string, React.ComponentType<BizPageProps>> = {
  devices: DevicesPage,
  tickets: TicketsPage,
  inspections: InspectionsPage,
  therapists: TherapistsPage,
  dashboard: DashboardPage,
};

export default { pages };
