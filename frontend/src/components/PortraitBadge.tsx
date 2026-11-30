import React, { useEffect, useRef, useState } from 'react';
import { getAvatarUrl } from '../assets/artAssets';

interface PortraitBadgeProps {
  entityId: string;
  fallbackText: string;
  accentColor?: string;
  size?: number;
  dead?: boolean;
  shape?: 'circle' | 'rounded';
  title?: string;
}

/**
 * 离线肖像徽章（双层静默回退）：
 * - 有图时呈现古典工笔水彩肖像 + 阵营色双环描边（亡国自动灰度降明）
 * - 缺失或加载失败时静默隐藏 <img>，无缝回退至程序化阵营色印章，零裂图零报错
 */
export const PortraitBadge: React.FC<PortraitBadgeProps> = ({
  entityId,
  fallbackText,
  accentColor = '#c8b38a',
  size = 36,
  dead = false,
  shape = 'circle',
  title,
}) => {
  const [failed, setFailed] = useState(false);
  const [loaded, setLoaded] = useState(false);
  const imgRef = useRef<HTMLImageElement | null>(null);

  useEffect(() => {
    setFailed(false);
    const el = imgRef.current;
    if (el && el.complete && el.naturalWidth > 0) {
      setLoaded(true);
    } else {
      setLoaded(false);
    }
  }, [entityId]);

  const radius = shape === 'circle' ? '50%' : '8px';

  return (
    <span
      className={`portrait-badge ${dead ? 'is-dead' : ''} ${loaded ? 'is-loaded' : ''}`}
      title={title}
      style={{
        width: size,
        height: size,
        borderRadius: radius,
        backgroundColor: accentColor,
        borderColor: accentColor,
      }}
    >
      <span className="portrait-fallback" style={{ fontSize: Math.max(11, Math.round(size * 0.44)) }}>
        {fallbackText}
      </span>
      {!failed && (
        <img
          ref={imgRef}
          src={getAvatarUrl(entityId)}
          alt={fallbackText}
          decoding="async"
          className="portrait-img"
          style={{ borderRadius: radius }}
          onLoad={() => setLoaded(true)}
          onError={(e) => {
            e.currentTarget.style.display = 'none';
            setFailed(true);
          }}
        />
      )}
    </span>
  );
};
