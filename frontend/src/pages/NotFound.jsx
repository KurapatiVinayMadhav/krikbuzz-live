import { Link } from 'react-router-dom';
import { ArrowLeft, Compass } from 'lucide-react';
import Brand from '../components/Brand';

export default function NotFound() {
  return (
    <div className="notfound">
      <Brand />
      <div className="notfound-card">
        <span className="empty-icon" aria-hidden="true">
          <Compass size={28} />
        </span>
        <p className="notfound-code">404</p>
        <h1>This page went for a six</h1>
        <p>The page you were looking for does not exist. Head back to the live match instead.</p>
        <div className="notfound-actions">
          <Link to="/" className="btn btn-outline">
            <ArrowLeft size={16} aria-hidden="true" /> Back home
          </Link>
          <Link to="/match/demo" className="btn btn-primary">
            Open live match
          </Link>
        </div>
      </div>
    </div>
  );
}
