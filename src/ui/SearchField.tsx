import { Field, FieldControl } from './Field'
import { Icon } from './Icon'
import { fieldInput } from './styles'

export function SearchField({ id, label, placeholder, value, onChange }: {
  id: string; label: string; placeholder: string; value: string; onChange: (value: string) => void
}) {
  return <div className="min-w-0">
    <Field id={id} label={label}><FieldControl className="pr-2.75">
      <Icon name="search" size={17} />
      <input className={fieldInput} id={id} type="search" value={value} placeholder={placeholder} onChange={(event) => onChange(event.target.value)} />
    </FieldControl></Field>
  </div>
}
