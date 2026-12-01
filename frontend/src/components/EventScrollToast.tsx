import React from 'react';
import { getSceneUrl, type SceneAssetKey } from '../assets/artAssets';

export interface EventBannerData {
  id: string;
  scene: SceneAssetKey;
  seal: string;
  title: string;
  text: string;
  focusPos?: number[] | null;
}

interface EventScrollToastProps {
  banner: EventBannerData | null;
  onFocus: (pos: number[] | null | undefined) => void;
  onClose: () => void;
}

export const EventScrollToast: React.FC<EventScrollToastProps> = ({ banner, onFocus, onClose }) => {
  if (!banner) return null;
  return (
    <div className="event-scroll-toast" role="status">
      <div className="event-scroll-art">
        <img
          src={getSceneUrl(banner.scene)}
          alt={banner.seal}
          onError={(e) => {
            e.currentTarget.style.display = 'none';
          }}
        />
        <span className="event-scroll-seal">{banner.seal}</span>
      </div>
      <div className="event-scroll-body">
        <div className="event-scroll-head">
          <span className="event-scroll-time">{banner.title}</span>
          <div className="event-scroll-head-actions">
            {banner.focusPos && (
              <button
                type="button"
                className="event-scroll-focus"
                onClick={() => onFocus(banner.focusPos)}
                title="镜头聚焦事发地"
              >
                聚焦
              </button>
            )}
            <button
              type="button"
              className="event-scroll-close"
              onClick={onClose}
              title="关闭事件卷轴"
            >
              ×
            </button>
          </div>
        </div>
        <div className="event-scroll-text">{banner.text}</div>
      </div>
    </div>
  );
};
