package android.net;
public final class Uri {
    private final String value;
    public Uri(String text) {value=text;}
    @Override public boolean equals(Object other) {return other instanceof Uri && value.equals(((Uri)other).value);}
    @Override public int hashCode() {return value.hashCode();}
}
