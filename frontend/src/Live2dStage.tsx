import type { CSSProperties } from 'react';
import { Live2D } from 'live2d-react';

type Live2dStageProps = {
  speaking: boolean;
  mouth: number;
  backendLabel: string;
};

const MODEL_JSON_PATH = '/models/Mao/Mao.model3.json';
const CORE_SCRIPT_SRC = '/cubism/core/live2dcubismcore.min.js';

function clamp(value: number, min: number, max: number) {
  return Math.min(max, Math.max(min, value));
}

export function Live2dStage({ speaking, mouth, backendLabel }: Live2dStageProps) {
  const talkLevel = clamp(mouth, 0, 1);
  const sway = speaking ? 4.6 - talkLevel * 0.9 : 7.2;

  return (
    <div
      className={`live2d-scene ${speaking ? 'speaking' : ''}`}
      style={
        {
          '--talk-level': talkLevel.toFixed(3),
          '--sway-speed': `${sway.toFixed(2)}s`,
        } as CSSProperties
      }
    >
      <div className="live2d-backdrop live2d-backdrop-a" />
      <div className="live2d-backdrop live2d-backdrop-b" />
      <div className="live2d-grid" />
      <div className="live2d-floor" />
      <div className="avatar-backend-pill">{backendLabel}</div>

      <div className="live2d-model-shell">
        <Live2D
          modelJsonPath={MODEL_JSON_PATH}
          coreScriptSrc={CORE_SCRIPT_SRC}
          className="live2d-model"
          style={{ width: '100%', height: '100%' }}
          canvasStyle={{ width: '100%', height: '100%' }}
          renderOptions={{
            fitMode: 'height',
            anchorX: 'center',
            anchorY: 'bottom',
            zoom: 1.06,
          }}
        />
      </div>
    </div>
  );
}
