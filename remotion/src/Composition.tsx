import { Audio } from "@remotion/media";
import {
  AbsoluteFill,
  CalculateMetadataFunction,
  Composition,
  Img,
  Sequence,
  interpolate,
  staticFile,
  useCurrentFrame,
} from "remotion";

export type Scene = {
  id: string;
  fromFrame: number;
  durationInFrames: number;
  title: string;
  narration: string;
  imageFile?: string;
};

export type Caption = {
  fromFrame: number;
  durationInFrames: number;
  text: string;
};

export type SideplotProps = {
  title: string;
  scenes: Scene[];
  captions: Caption[];
  audioFile?: string;
};

const FPS = 30;
const MAX_DURATION_FRAMES = 45 * FPS;
const LOCAL_ASSET = /^[A-Za-z0-9][A-Za-z0-9/_-]*\.(?:mp3|wav|m4a|png|jpe?g|webp)$/i;

const defaultProps: SideplotProps = {
  title: "The signal arrived early",
  scenes: [{
    id: "opening",
    fromFrame: 0,
    durationInFrames: 150,
    title: "Before the call",
    narration: "A strange signal arrived before anyone transmitted.",
  }],
  captions: [{ fromFrame: 0, durationInFrames: 90, text: "THE SIGNAL ARRIVED EARLY" }],
};

const localFile = (value: string): string => {
  if (!LOCAL_ASSET.test(value) || value.split("/").some((part) => part === "." || part === "..")) {
    throw new Error(`Only relative local media paths are allowed: ${value}`);
  }
  return value;
};

const validateProps = (props: SideplotProps): number => {
  if (!props.title.trim() || props.scenes.length === 0) {
    throw new Error("A title and at least one scene are required");
  }
  let endFrame = 0;
  for (const scene of props.scenes) {
    if (!scene.id.trim() || !scene.title.trim() || !scene.narration.trim() ||
      !Number.isInteger(scene.fromFrame) || scene.fromFrame < 0 ||
      !Number.isInteger(scene.durationInFrames) || scene.durationInFrames <= 0) {
      throw new Error(`Invalid scene timing or content: ${scene.id}`);
    }
    if (scene.imageFile) localFile(scene.imageFile);
    endFrame = Math.max(endFrame, scene.fromFrame + scene.durationInFrames);
  }
  for (const caption of props.captions) {
    if (!caption.text.trim() || !Number.isInteger(caption.fromFrame) || caption.fromFrame < 0 ||
      !Number.isInteger(caption.durationInFrames) || caption.durationInFrames <= 0) {
      throw new Error("Invalid caption timing or content");
    }
    endFrame = Math.max(endFrame, caption.fromFrame + caption.durationInFrames);
  }
  if (props.audioFile) localFile(props.audioFile);
  if (endFrame <= 0 || endFrame > MAX_DURATION_FRAMES) {
    throw new Error(`Composition duration must be between 1 and ${MAX_DURATION_FRAMES} frames`);
  }
  return endFrame;
};

const calculateMetadata: CalculateMetadataFunction<SideplotProps> = ({ props }) => ({
  durationInFrames: validateProps(props),
});

const SceneCard: React.FC<{ scene: Scene }> = ({ scene }) => {
  const frame = useCurrentFrame();
  const opacity = interpolate(frame, [0, 12], [0, 1], { extrapolateRight: "clamp" });
  return (
    <AbsoluteFill style={{ opacity, justifyContent: "center", padding: 96, color: "#f4efe6" }}>
      {scene.imageFile ? (
        <Img src={staticFile(localFile(scene.imageFile))} style={{ position: "absolute", inset: 0, width: "100%", height: "100%", objectFit: "cover", opacity: 0.26 }} />
      ) : null}
      <div style={{ position: "relative", fontFamily: "Arial, sans-serif", fontSize: 58, fontWeight: 700, lineHeight: 1.08 }}>
        {scene.title}
      </div>
      <div style={{ position: "relative", marginTop: 34, fontFamily: "Arial, sans-serif", fontSize: 38, lineHeight: 1.35, color: "#d5d0c9" }}>
        {scene.narration}
      </div>
    </AbsoluteFill>
  );
};

const CaptionCard: React.FC<{ text: string }> = ({ text }) => (
  <AbsoluteFill style={{ justifyContent: "flex-end", alignItems: "center", padding: "0 80px 240px" }}>
    <div style={{ maxWidth: 920, padding: "18px 26px", backgroundColor: "rgba(0,0,0,0.78)", color: "#ffffff", fontFamily: "Arial, sans-serif", fontSize: 42, fontWeight: 700, textAlign: "center", lineHeight: 1.15 }}>
      {text}
    </div>
  </AbsoluteFill>
);

export const SideplotComposition: React.FC<SideplotProps> = (props) => {
  validateProps(props);
  return (
    <AbsoluteFill style={{ backgroundColor: "#101114" }}>
      {props.audioFile ? <Audio src={staticFile(localFile(props.audioFile))} /> : null}
      <AbsoluteFill style={{ justifyContent: "flex-start", padding: "108px 80px", color: "#f1bd64", fontSize: 30, fontFamily: "Arial, sans-serif", letterSpacing: 2 }}>
        {props.title}
      </AbsoluteFill>
      {props.scenes.map((scene) => (
        <Sequence key={scene.id} from={scene.fromFrame} durationInFrames={scene.durationInFrames}>
          <SceneCard scene={scene} />
        </Sequence>
      ))}
      {props.captions.map((caption, index) => (
        <Sequence key={`${caption.fromFrame}-${index}`} from={caption.fromFrame} durationInFrames={caption.durationInFrames}>
          <CaptionCard text={caption.text} />
        </Sequence>
      ))}
    </AbsoluteFill>
  );
};

export const SideplotVertical: React.FC = () => (
  <Composition
    id="SideplotVertical"
    component={SideplotComposition}
    durationInFrames={150}
    fps={FPS}
    width={1080}
    height={1920}
    defaultProps={defaultProps}
    calculateMetadata={calculateMetadata}
  />
);
