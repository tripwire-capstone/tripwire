import { Routes, Route } from 'react-router-dom';
import AppLayout from './components/AppLayout';
import { OpenDefaultProject, ProjectScope } from './components/Project';
import { SessionProvider } from './components/Session';
import Home from './pages/Home';
import TripwireList from './pages/TripwireList';
import NewTripwire from './pages/NewTripwire';
import TripwireDetail from './pages/TripwireDetail';
import Traces from './pages/Traces';
import NotFound from './pages/NotFound';
import Settings from './pages/Settings';
import Members from './pages/Members';
import Device from './pages/Device';
import ProjectSetup from './pages/ProjectSetup';
import Setup from './pages/Setup';
import SignIn from './pages/SignIn';
import Dev from './pages/Dev'; // dev view

// Every route exists from the start, so page work never needs to edit this file.
// A project's pages live under /p/<Laminar project id>/ (components/Project.jsx sets the current
// project for them). Sign-in and first-time setup are outside any project; anything else without a
// project ("/", old "/signals/12" links) opens the same page in the default project.
export default function App() {
  return (
    <SessionProvider>
      <Routes>
        <Route path="/signin" element={<SignIn />} />
        <Route path="/setup" element={<Setup />} />
        <Route path="/device" element={<Device />} />
        <Route path="/p/:projectId" element={<ProjectScope />}>
          <Route path="setup" element={<ProjectSetup />} />
          <Route element={<AppLayout />}>
            <Route index element={<Home />} />
            <Route path="signals" element={<TripwireList />} />
            <Route path="signals/new" element={<NewTripwire />} />
            <Route path="signals/:id" element={<TripwireDetail />} />
            <Route path="traces" element={<Traces />} />
            <Route path="members" element={<Members />} />
            <Route path="settings" element={<Settings />} />
            {/* dev view: developer-only page, no sidebar link */}
            <Route path="dev" element={<Dev />} />
            <Route path="*" element={<NotFound />} />
          </Route>
        </Route>
        <Route path="*" element={<OpenDefaultProject />} />
      </Routes>
    </SessionProvider>
  );
}
