import { Navigate } from 'react-router-dom';

// Where Laminar's own sign-in page leads (the load balancer redirects /sign-in here). People never
// use Laminar, so it simply opens Tripwire.
export default function SignIn() {
  return <Navigate to="/" replace />;
}
