export interface NongyneSigner {
    user_id: number;
    role: string;
    signed_at?: string | null;
}

export interface NongyneDiagnosisBase {
    gross_description?: string;
    microscopic_description?: string;
    diagnosis?: string;
    comment?: string;
}

export interface NongyneDiagnosisCreate extends NongyneDiagnosisBase {
    case_id: number;
    diagnosis_order?: number;
    entry_type?: string;
    revision_reason?: string;
}

export interface NongyneDiagnosisUpdate extends NongyneDiagnosisBase {
    revision_reason?: string;
    status?: string;
    slide_quality?: string;
    stain_quality?: string;
    signers?: NongyneSigner[];
}

export interface NongyneDiagnosisRevise extends NongyneDiagnosisBase {
    revision_reason: string;
    entry_type: string;
}

export interface NongyneDiagnosisResponse extends NongyneDiagnosisBase {
    id: number;
    case_id: number;
    previous_version_id?: number;
    diagnosis_order: number;
    entry_type: string;
    diagnosis_at?: string;
    revision_reason?: string;
    status: string;
    /** A report after the first, saved but in no published report yet. */
    is_open_addendum?: boolean;
    signers?: NongyneSigner[];
    created_at: string;
    updated_at: string;
}
