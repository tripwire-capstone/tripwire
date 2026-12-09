export interface DbSnapshot {
  id: string;
  // "available" once finished
  status: string;
}

export interface VolumeSnapshot {
  id: string;
  // "completed" once finished
  state: string;
}

export interface Snapshots {
  db: DbSnapshot[];
  volumes: VolumeSnapshot[];
}
